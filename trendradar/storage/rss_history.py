"""Read-only RSS acquisition deduplication across retained daily SQLite files.

Not a delivery ledger: this prevents re-discovery, not lost-notification retries.
"""
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import sqlite3


def exclude_previous_days(candidates, data_dir, current_date, lookback_days=14):
    if not candidates:
        return candidates
    today = date.fromisoformat(current_date)
    earliest = today - timedelta(days=lookback_days - 1)
    seen_guids, seen_urls = set(), set()
    feed_ids = list(candidates)
    placeholders = ','.join('?' for _ in feed_ids)
    for path in sorted(Path(data_dir, 'rss').glob('*.db')):
        try:
            file_date = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if not earliest <= file_date < today:
            continue
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
                rows = conn.execute(
                    f'SELECT feed_id, guid, url FROM rss_items WHERE feed_id IN ({placeholders})',
                    feed_ids,
                )
                for feed_id, guid, url in rows:
                    if guid:
                        seen_guids.add((feed_id, guid))
                    if url:
                        seen_urls.add((feed_id, url))
        except sqlite3.Error as exc:
            # Prefer a possible duplicate to silently discarding a fresh article.
            print(f'[RSS] 历史去重读取失败 {path.name}: {exc}')
    result = {}
    for feed_id, items in candidates.items():
        remaining = [item for item in items
                     if not ((item.guid and (feed_id, item.guid) in seen_guids)
                             or (item.url and (feed_id, item.url) in seen_urls))]
        if remaining:
            result[feed_id] = remaining
    removed = sum(map(len, candidates.values())) - sum(map(len, result.values()))
    if removed:
        print(f'[RSS] 跨日去重：跳过 {removed} 条已采集内容')
    return result
