import copy
from datetime import datetime
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from trendradar.crawler.rss import RSSFeedConfig, RSSFetcher
from trendradar.crawler.rss.eastmoney import (
    SHANGHAI, decode_page, fetch_stock_news, load_watchlist, parse_article,
)
from trendradar.storage.base import RSSData
from trendradar.storage.local import LocalStorageBackend
from trendradar.core.analyzer import count_rss_frequency
from trendradar.core.frequency import load_frequency_words
from trendradar.notification.compact import compact_batches

NOW = datetime(2026, 9, 17, 18, 0, tzinfo=SHANGHAI)


def row(code='202609173877195462', title='美光新增封装测试产能', date='2026-09-17 13:22:06', kind='CMS'):
    return {'Art_Code':code, 'Art_Title':title, 'Art_ShowTime':date, 'Np_dst':kind}


def response(rows, page=1):
    return Mock(text=json.dumps({'code':1, 'data':{'page_index':page,'list':rows}}))


class EastmoneyTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(load_watchlist())
        self.config.update(page_size=2, max_pages=3, page_interval_seconds=0)
        self.session = Mock()

    def fetch(self):
        return fetch_stock_news('eastmoney-micron', self.session, 15, now=NOW, config=self.config)

    def test_schema_rejects_observed_wrong_search_result(self):
        wrong = {'code':0,'result':{'passportWeb':[{'alias':'达利食品'}]}}
        with self.assertRaises(ValueError): decode_page('jQuery123('+json.dumps(wrong)+')', 1)
        with self.assertRaises(ValueError): decode_page('<html>captcha</html>', 1)
        with self.assertRaises(ValueError): decode_page(response([], 1).text, 2)
        self.assertEqual(decode_page('callback('+response([]).text+');', 1), [])

    def test_canonical_url_time_and_html(self):
        item = parse_article(row(title='<em>美光</em> &amp; 新产能'))
        self.assertEqual(item.title, '美光 & 新产能')
        self.assertEqual(item.published_at, '2026-09-17T13:22:06+08:00')
        self.assertEqual(item.url, 'https://finance.eastmoney.com/a/202609173877195462.html')
        self.assertIsNone(parse_article(row(kind='CFH')))
        for bad in [row(code='bad'),row(title=''),row(date='bad'),{'Art_Title':'美光'}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError): parse_article(bad)

    def test_paginate_deduplicate_and_stop_at_cutoff(self):
        a = row()
        b = row('202609173877195463')
        old = row('202609103877195464',date='2026-09-10 13:22:06')
        self.session.get.side_effect = [response([a,b]),response([b,old],2)]
        self.assertEqual(len(self.fetch()), 2)
        self.assertEqual(self.session.get.call_count, 2)
        request = self.session.get.call_args.kwargs['params']
        self.assertEqual(request['pageIndex'], 2)
        self.assertEqual(request['mTypeAndCode'], '105.MU')
        self.assertEqual(request['cfh'], 0)

    def test_repeated_page_or_future_date_fails(self):
        page = [row(),row('202609173877195463')]
        self.session.get.side_effect = [response(page),response(page,2)]
        with self.assertRaises(ValueError): self.fetch()
        self.session.get.side_effect = None
        self.session.get.return_value = response([row(date='2026-09-18 00:00:00')])
        with self.assertRaises(ValueError): self.fetch()

    def test_page_limit_warns_but_preserves_news(self):
        self.config['max_pages'] = 1
        self.session.get.return_value = response([row(),row('202609173877195463')])
        with patch('builtins.print') as log:
            self.assertEqual(len(self.fetch()), 2)
            self.assertIn('WARNING', log.call_args.args[0])

    def test_company_ids_must_be_registered(self):
        with self.assertRaises(ValueError):
            fetch_stock_news('eastmoney-unknown', self.session, 15, now=NOW, config=self.config)
        self.session.get.assert_not_called()

    def test_fetcher_integration_and_rss_unaffected(self):
        for company in self.config['companies']:
            feed = RSSFeedConfig(company['id'],company['name'],'https://quote.eastmoney.com/')
            fetcher = RSSFetcher([feed])
            fetcher.session = Mock()
            fetcher.session.get.return_value = response([row()])
            items, error = fetcher.fetch_feed(feed)
            self.assertIsNone(error)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].feed_id, company['id'])
            self.assertEqual(fetcher.session.get.call_args.kwargs['params']['mTypeAndCode'], company['quote_code'])
        feed = RSSFeedConfig('regular','Regular','https://example.com/rss')
        fetcher = RSSFetcher([feed])
        fetcher.session = Mock()
        fetcher.session.get.return_value = Mock(text='<rss version="2.0"><channel><title>T</title><item><title>T</title><link>https://example.com/a</link></item></channel></rss>')
        items, error = fetcher.fetch_feed(feed)
        self.assertIsNone(error)
        self.assertEqual(items[0].url, 'https://example.com/a')
        fetcher.session.get.assert_called_once_with(feed.url,timeout=15)

    def test_source_retains_associated_headline_without_name_and_dedups(self):
        article = {'title':'新工厂提前投产','url':'https://finance.eastmoney.com/a/202609173877195462.html',
                   'published_at':'2026-09-17T13:22:06+08:00'}
        items = [dict(article,feed_id='eastmoney-micron',feed_name='美光'),
                 dict(article,feed_id='eastmoney-hynix',feed_name='海力士')]
        stats = count_rss_frequency(items,*load_frequency_words('/app/config/frequency_words.txt'),new_items=items,quiet=True)[0]
        self.assertEqual(sum(g['count'] for g in stats), 1)
        text = '\n'.join(compact_batches({},rss_items=stats))
        self.assertIn('新工厂提前投产',text)
        self.assertIn('13:22',text)
        self.assertNotIn('RSS统计',text)

    def test_baseline_prevents_repeat_but_keeps_new_article(self):
        feed = RSSFeedConfig('eastmoney-micron','美光','https://quote.eastmoney.com/us/MU.html')
        fetcher = RSSFetcher([feed])
        fetcher.session = Mock()
        fetcher.session.get.return_value = response([row()])
        items, error = fetcher.fetch_feed(feed)
        self.assertIsNone(error)
        with tempfile.TemporaryDirectory() as tmp:
            backend = LocalStorageBackend(tmp)
            try:
                for item in items:
                    item.crawl_time = item.first_time = item.last_time = '18:00'
                baseline = RSSData('2026-09-17','18:00',{feed.id:items},{feed.id:feed.name},[])
                self.assertTrue(backend.save_rss_data(baseline))
                next_poll = RSSData('2026-09-17','18:10',{feed.id:items},{feed.id:feed.name},[])
                self.assertFalse(backend.detect_new_rss_items(next_poll))
                fetcher.session.get.return_value = response([row('202609173877195499')])
                new, _ = fetcher.fetch_feed(feed)
                for item in new:
                    item.crawl_time = item.first_time = item.last_time = '18:10'
                current = RSSData('2026-09-17','18:10',{feed.id:items+new},{feed.id:feed.name},[])
                self.assertTrue(backend.save_rss_data(current))
                found = backend.detect_new_rss_items(current)
                self.assertEqual(len(found[feed.id]), 1)
            finally:
                backend.cleanup()


if __name__ == '__main__':
    unittest.main()
