"""Run inside the pinned image; all HTTP sends are mocked, retention uses tmpdir."""
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch, Mock
from zoneinfo import ZoneInfo

from trendradar.core.frequency import load_frequency_words, matches_word_groups
from trendradar.core.loader import load_config
from trendradar.core.analyzer import count_rss_frequency
from trendradar.notification.compact import compact_batches
from trendradar.notification.batch import add_batch_headers
from trendradar.notification.splitter import split_content_into_batches
from trendradar.notification.senders import send_to_generic_webhook
from trendradar.notification.dispatcher import NotificationDispatcher
from trendradar.storage.local import LocalStorageBackend

NOW = datetime(2026, 9, 17, 16, 5, tzinfo=ZoneInfo('Asia/Shanghai'))

def groups(*items):
    return [{'word': 'test', 'count': len(items), 'titles': list(items)}]

def report(*items):
    return {'stats': groups(*items), 'new_titles': [], 'failed_ids': []}

class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.words = load_frequency_words('/app/config/frequency_words.txt')

    def test_keyword_parser_and_recall(self):
        self.assertEqual(len(self.words[0]), 9)
        for group in self.words[0]:
            for word in group['normal']:
                self.assertTrue(word['is_regex'])
        positive = [
            '美联储加息25个基点', '国家统计局：工业增加值增长', '两部门推动集成电路攻关', '美国8月核心CPI同比上涨', '看好AI推升需求', 'OpenAI今年不会IPO', 'A surprise Fed rate cut changes Treasury yields',
            'Bitcoin ETF sees outflows', 'Stablecoin issuer reports reserve shortfall',
            'NVIDIA raises revenue guidance', '万科前董事会主席被限高',
            'Trump threatens EU with tariffs', 'Oil falls as ceasefire talks progress',
            '港口罢工影响汽车供应链', 'Hospital vaccine trial achieves primary endpoint',
            '体育公司财报：净利润增长', '游戏行业监管新规发布',
            '华尔街见闻早餐FM-Radio | 2026年9月17日', '习近平就发展先进制造业作出重要指示',
        ]
        for title in positive:
            with self.subTest(title=title):
                self.assertTrue(matches_word_groups(title, *self.words))

    def test_noise_and_english_word_boundaries(self):
        for title in ['星座运势：今日财运', '比特币课程优惠码限时领取',
                      '双节将至！财联社VIP大额时长补偿包限时派发',
                      'Celebrity wedding photos go viral', 'Football results tonight',
                      'New training routine for marathon runners', 'A chair makeover', '']:
            with self.subTest(title=title):
                self.assertFalse(matches_word_groups(title, *self.words))

    def test_real_rss_analyzer_timestamp_survives(self):
        raw = [{'title': 'Fed changes rates', 'url': 'https://example.com/a',
                'published_at': '2026-09-17T06:00:00Z', 'feed_name': 'Example'}]
        stats, _ = count_rss_frequency(raw, *self.words, new_items=raw, quiet=True)
        text = '\n'.join(compact_batches({}, rss_items=stats, get_time_func=lambda: NOW))
        self.assertIn('14:00', text)
        self.assertIn('发布', text)
        self.assertNotIn('16:05', text)

    def test_hotlist_and_rss_are_retained_by_display_settings(self):
        config = load_config('/app/config/config.yaml')
        self.assertEqual(config['STORAGE']['LOCAL']['RETENTION_DAYS'], 14)
        hot = report({'title': '美联储加息', 'time_display': '15:00', 'url': 'https://example.com/h'})
        rss = groups({'title': 'Bitcoin ETF flows', 'time_display': '09-17 14:00', 'url': 'https://example.com/r'})
        rd, ri, rn, ai, sa = NotificationDispatcher._apply_display_regions(
            None, hot, config['DISPLAY']['REGIONS'], rss)
        with patch.dict(os.environ, NEWS_ONLY='true'):
            batches = split_content_into_batches(rd, 'wework', rss_items=ri,
                region_order=config['DISPLAY']['REGION_ORDER'], mode='incremental',
                get_time_func=lambda: NOW)
        text = '\n'.join(batches)
        self.assertIn('美联储加息', text)
        self.assertIn('Bitcoin ETF flows', text)
        for forbidden in ['总新闻', '热榜', '统计', '类型', '更新时间', 'TrendRadar']:
            self.assertNotIn(forbidden, text)

    def test_same_article_deduplicated_but_distinct_urls_preserved(self):
        item = {'title': 'Fed statement', 'url': 'https://example.com/a?id=1&utm_source=rss'}
        duplicate = {**item, 'url': 'https://example.com/a?id=1'}
        distinct = {**item, 'url': 'https://example.com/a?id=2'}
        batches = compact_batches(report(item), rss_items=groups(duplicate, distinct), get_time_func=lambda: NOW)
        self.assertEqual('\n'.join(batches).count('Fed statement'), 2)

    def test_empty_report_never_creates_placeholder(self):
        with patch.dict(os.environ, NEWS_ONLY='true'):
            self.assertEqual(split_content_into_batches(report(), 'wework'), [])

    def test_missing_time_is_collection_time(self):
        text = compact_batches(report({'title': '新闻'}), get_time_func=lambda: NOW)[0]
        self.assertIn('09-17 16:05 采集', text)
        self.assertNotIn('发布', text)

    def test_size_limit_and_no_truncation_or_batch_headers(self):
        items = [{'title': f'文章{i} ' + '政经😀' * 250, 'url': f'https://example.com/{i}'} for i in range(3)]
        batches = compact_batches(report(*items), max_bytes=500, get_time_func=lambda: NOW)
        with patch.dict(os.environ, NEWS_ONLY='true'):
            final = add_batch_headers(batches, 'wework', 500)
        self.assertTrue(all(len(x.encode('utf-8')) <= 500 for x in final))
        self.assertEqual(''.join(final).count('😀'), 750)
        self.assertNotIn('批次', ''.join(final))
        for i in range(3):
            self.assertIn(f'https://example.com/{i}', ''.join(final))

    def test_markdown_links_and_mention_escaping(self):
        text = compact_batches(report({'title': 'A [test] @everyone',
                'url': 'https://example.com/a(b)'}), get_time_func=lambda: NOW)[0]
        self.assertIn(r'\[test\]', text)
        self.assertNotIn('@everyone', text)
        self.assertIn('a%28b%29', text)

    def test_actual_sender_payload_without_network(self):
        rss = groups({'title': 'Bitcoin rises', 'time_display': '09-17 15:00', 'url': 'https://example.com/btc'})
        with patch.dict(os.environ, NEWS_ONLY='true'), \
             patch('trendradar.notification.senders.requests.post', return_value=Mock(status_code=204)) as post:
            ok = send_to_generic_webhook('https://example.invalid/test', '{"content":"{content}"}',
                report({'title': '央行决议', 'time_display': '15:30'}), '增量分析',
                split_content_func=split_content_into_batches, rss_items=rss, mode='incremental', batch_size=1800)
            self.assertTrue(ok)
            payload = post.call_args.kwargs['json']
            self.assertEqual(set(payload), {'content'})
            self.assertIn('Bitcoin rises', payload['content'])
            self.assertIn('央行决议', payload['content'])
            self.assertNotIn('总新闻', payload['content'])

    def test_retention_cleans_all_dated_data_and_preserves_recent_latest(self):
        with tempfile.TemporaryDirectory() as root:
            for kind in ['news', 'rss', 'html', 'txt']:
                for date in ['2026-09-02', '2026-09-03', '2026-09-04', '2026-09-17']:
                    path = Path(root, kind, date + '.db') if kind in ['news', 'rss'] else Path(root, kind, date, 'report.txt')
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
            latest = Path(root, 'html/latest/report.html')
            latest.parent.mkdir(); latest.touch()
            backend = LocalStorageBackend(root)
            with patch.object(backend, '_get_configured_time', return_value=NOW):
                self.assertEqual(backend.cleanup_old_data(14), 8)
            for kind in ['news', 'rss', 'html', 'txt']:
                self.assertFalse(list(Path(root, kind).glob('2026-09-02*')))
                self.assertFalse(list(Path(root, kind).glob('2026-09-03*')))
                self.assertTrue(list(Path(root, kind).glob('2026-09-04*')))
                self.assertTrue(list(Path(root, kind).glob('2026-09-17*')))
            self.assertTrue(latest.exists())

if __name__ == '__main__':
    unittest.main(verbosity=2)
