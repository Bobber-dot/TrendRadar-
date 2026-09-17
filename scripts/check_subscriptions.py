"""Probe requested feeds with the production parser. Optional explicit baseline seed.

--seed stores new feed snapshots without invoking reports, AI, or notifications.
It skips feeds already present today. No writes happen if any probe fails.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3

import yaml
from trendradar.crawler.rss import RSSFeedConfig, RSSFetcher
from trendradar.core.rss_policy import load_source_groups
from trendradar.storage.base import RSSData
from trendradar.storage.local import LocalStorageBackend
from trendradar.utils.time import get_configured_time

parser = argparse.ArgumentParser()
parser.add_argument('--seed', action='store_true')
parser.add_argument('--source-file', default='/app/config/config.yaml')
parser.add_argument('--feed-prefix', default='', help='Probe/seed only selected IDs with this prefix')
parser.add_argument('--data-dir', default='/app/output')
args = parser.parse_args()
selected = {g['source_id'] for g in load_source_groups() if g['source_id'].startswith(args.feed_prefix)}
if not selected:
    raise SystemExit('No selected sources match the prefix')
source_config = yaml.safe_load(Path(args.source_file).read_text())
configs = source_config.get('rss', source_config)['feeds']
feeds = [RSSFeedConfig(id=c['id'],name=c['name'],url=c['url'],max_items=0) for c in configs if c['id'] in selected]
if {f.id for f in feeds} != selected:
    raise SystemExit('Missing selected feed configuration')

def probe(feed):
    fetcher = RSSFetcher([feed], timeout=25)
    try:
        items, error = fetcher.fetch_feed(feed)
    finally:
        fetcher.session.close()
    if not items and not error:
        error = 'Empty feed; baseline not safe to initialize'
    return feed, items, error

with ThreadPoolExecutor(max_workers=3) as pool:
    results = list(pool.map(probe,feeds))
report = [{'id':f.id,'count':len(items),'error':error,
           'latest_published_at':max((i.published_at for i in items),default=''),
           'undated':sum(not i.published_at for i in items)} for f,items,error in results]
print(json.dumps(report,ensure_ascii=False,indent=2))
if any(error for _,_,error in results):
    raise SystemExit('Some feeds failed; nothing seeded')
if args.seed:
    now = get_configured_time('Asia/Shanghai')
    date, crawl_time = now.strftime('%Y-%m-%d'), now.strftime('%H:%M')
    db_path = Path(args.data_dir,'rss',date+'.db')
    existing = set()
    if db_path.exists():
        with sqlite3.connect(db_path.resolve().as_uri()+'?mode=ro',uri=True) as conn:
            existing = {r[0] for r in conn.execute('SELECT DISTINCT feed_id FROM rss_items')}
    data = {}
    for feed,items,_ in results:
        if feed.id in existing:
            print('Already initialized today:', feed.id)
            continue
        for item in items:
            item.crawl_time = item.first_time = item.last_time = crawl_time
        data[feed.id] = items
    if data:
        backend = LocalStorageBackend(args.data_dir)
        try:
            ok = backend.save_rss_data(RSSData(date=date,crawl_time=crawl_time,
                 items=data,id_to_name={f.id:f.name for f in feeds if f.id in data},failed_ids=[]))
            if not ok:
                raise SystemExit('Baseline storage failed')
        finally:
            backend.cleanup()
    audit_name = 'eastmoney-check.json' if args.feed_prefix == 'eastmoney-' else 'subscription-check.json'
    audit = Path(args.data_dir,'html',date,audit_name)
    audit.parent.mkdir(parents=True,exist_ok=True)
    audit.write_text(json.dumps({'checked_at':now.isoformat(),'feeds':report,
        'seeded_sources':list(data),'notifications_sent':False},ensure_ascii=False,indent=2))
    print('Baseline complete; no notification or AI invoked.')
