import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from trendradar.core.analyzer import count_rss_frequency
from trendradar.core.frequency import load_frequency_words
from trendradar.core.rss_policy import load_source_groups
from trendradar.notification.compact import compact_batches

class SourcePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = load_frequency_words('/app/config/frequency_words.txt')

    def stats(self, items):
        return count_rss_frequency(items, *self.rules, new_items=items, quiet=True)[0]

    def item(self, feed, title='Separated Signal Libraries: Packing and Saturation',url=None):
        return {'feed_id':feed,'feed_name':feed,'title':title,'url':url or 'https://example.com/'+feed,
                'published_at':'2026-09-17T04:00:00Z'}

    def test_official_sources_keep_non_keyword_titles(self):
        for feed in ['fed-monetary','ecb-press','bis-research','arxiv-q-fin','arxiv-econ']:
            with self.subTest(feed=feed):
                stats=self.stats([self.item(feed)])
                self.assertEqual(sum(g['count'] for g in stats),1)
                self.assertTrue(compact_batches({},rss_items=stats))

    def test_other_media_still_filtered(self):
        self.assertEqual(self.stats([self.item('fox-news-latest')]),[])
        self.assertEqual(self.stats([self.item('unknown', 'Bitcoin coupon code')]),[])
        self.assertTrue(self.stats([self.item('fox-news-latest','Fed raises interest rates')]))

    def test_keyword_configuration_not_mutated(self):
        before=copy.deepcopy(self.rules)
        self.stats([self.item('arxiv-econ')])
        self.assertEqual(self.rules,before)

    def test_crosslisted_papers_not_duplicated_in_report(self):
        stats=self.stats([self.item('arxiv-econ',url='https://arxiv.org/abs/2609.12345'),
                          self.item('arxiv-q-fin',url='https://arxiv.org/abs/2609.12345')])
        self.assertEqual(sum(g['count'] for g in stats),1)

    def test_empty_title_not_included(self):
        self.assertEqual(self.stats([self.item('arxiv-econ','  ')]),[])

    def test_missing_policy_reverts_to_keywords(self):
        with patch.dict(os.environ, RSS_SOURCE_POLICY_PATH='/tmp/no-such-source-policy.yaml'):
            self.assertEqual(self.stats([self.item('arxiv-econ')]),[])

    def test_bad_policy_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp,'policy.yaml')
            path.write_text('include_sources:\n  - id: same\n  - id: same\n')
            with patch.dict(os.environ,RSS_SOURCE_POLICY_PATH=str(path)):
                with self.assertRaises(ValueError): load_source_groups()

if __name__=='__main__':
    unittest.main(verbosity=2)
