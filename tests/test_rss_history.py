import tempfile
import unittest
from pathlib import Path
from trendradar.storage.local import LocalStorageBackend
from trendradar.storage.base import RSSItem, RSSData
from trendradar.storage.rss_history import exclude_previous_days

class HistoryTests(unittest.TestCase):
    def item(self, url='https://example.com/paper',guid='paper-v1',feed='research',time='00:00'):
        return RSSItem(title='A paper',feed_id=feed,url=url,guid=guid,crawl_time=time,first_time=time,last_time=time)

    def save(self, backend, date, items, time='00:00'):
        grouped={}
        for i in items: grouped.setdefault(i.feed_id,[]).append(i)
        data=RSSData(date=date,crawl_time=time,items=grouped,id_to_name={k:k for k in grouped},failed_ids=[])
        self.assertTrue(backend.save_rss_data(data))
        return data

    def test_midnight_old_items_excluded_new_items_retained(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend=LocalStorageBackend(tmp)
            try:
                self.save(backend,'2026-09-17',[self.item(time='23:50')],time='23:50')
                today=self.save(backend,'2026-09-18',[self.item(),self.item('https://example.com/new','paper-v2')])
                new=backend.detect_new_rss_items(today)
                self.assertEqual([i.guid for i in new['research']],['paper-v2'])
            finally: backend.cleanup()

    def test_guid_or_url_detects_previous_article(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend=LocalStorageBackend(tmp)
            try:
                self.save(backend,'2026-09-17',[self.item()])
                candidates={'research':[self.item('https://example.com/changed','paper-v1'),
                                       self.item('https://example.com/paper',''),
                                       self.item('https://example.com/new','new')]}
                result=exclude_previous_days(candidates,tmp,'2026-09-18')
                self.assertEqual([i.guid for i in result['research']],['new'])
            finally: backend.cleanup()

    def test_other_source_not_suppressed(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend=LocalStorageBackend(tmp)
            try:
                self.save(backend,'2026-09-17',[self.item()])
                candidates={'other':[self.item(feed='other')]}
                self.assertEqual(exclude_previous_days(candidates,tmp,'2026-09-18'),candidates)
            finally: backend.cleanup()

    def test_current_future_and_expired_files_do_not_suppress(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend=LocalStorageBackend(tmp)
            try:
                for day in ['2026-09-01','2026-09-18','2026-09-19']:
                    self.save(backend,day,[self.item()])
                candidates={'research':[self.item()]}
                self.assertEqual(exclude_previous_days(candidates,tmp,'2026-09-18'),candidates)
            finally: backend.cleanup()

    def test_unreadable_history_does_not_drop_fresh_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp,'rss','2026-09-17.db');path.parent.mkdir();path.write_text('broken')
            candidates={'research':[self.item()]}
            self.assertEqual(exclude_previous_days(candidates,tmp,'2026-09-18'),candidates)

if __name__=='__main__': unittest.main(verbosity=2)
