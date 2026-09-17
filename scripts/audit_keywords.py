"""Read-only keyword replay: unique (source, URL/title) across retained daily DBs.

Usage inside the app image: python /audit_keywords.py --output /audit.json
Does not crawl, update delivery state or send notifications.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
from trendradar.core.frequency import load_frequency_words, matches_word_groups

parser = argparse.ArgumentParser()
parser.add_argument('--data-dir', default='/app/output')
parser.add_argument('--output')
args = parser.parse_args()
words = load_frequency_words('/app/config/frequency_words.txt')
seen, counts, excluded, kept = set(), Counter(), [], []
for kind, table, source_col in [('news', 'news_items', 'platform_id'), ('rss', 'rss_items', 'feed_id')]:
    for file in sorted(Path(args.data_dir, kind).glob('*.db')):
        with sqlite3.connect(file.resolve().as_uri() + '?mode=ro', uri=True) as conn:
            for title, url, source in conn.execute(f'SELECT title, url, {source_col} FROM {table}'):
                key = (source, url or title)
                if key in seen:
                    continue
                seen.add(key)
                matches = matches_word_groups(title, *words)
                counts[f'{kind}_total'] += 1
                counts[f'{kind}_matched'] += int(matches)
                row = {'source': source, 'title': title, 'url': url}
                (kept if matches else excluded).append(row)
result = {'note': '历史缓存标题回放，未按发布时间过滤；通过率不等于准确率或召回率。',
          'counts': dict(counts), 'excluded': excluded, 'matched': kept}
if args.output:
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2))
print(json.dumps({'counts': dict(counts), 'excluded_examples': excluded[:25]}, ensure_ascii=False, indent=2))
