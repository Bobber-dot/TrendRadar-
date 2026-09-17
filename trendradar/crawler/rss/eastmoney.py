"""Adapt Eastmoney's public, stock-associated CMS list to the RSS pipeline.

Protocol verified against quote.eastmoney.com/newstatic/build/us2.js.
This is a public website endpoint, not the contracted Choice API. Never treat
HTTP 200 alone as success. No search/passport, guba, or CFH fallback is used.
"""
from datetime import datetime, timedelta
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo

import yaml

from .parser import ParsedRSSItem

ENDPOINT = 'https://np-listapi.eastmoney.com/comm/web/getListInfo'
SHANGHAI = ZoneInfo('Asia/Shanghai')


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def clean_text(value):
    if not isinstance(value, str):
        raise ValueError('Eastmoney text field is not a string')
    parser = _Text()
    parser.feed(value)
    return ' '.join(unescape(''.join(parser.parts)).split())


def load_watchlist():
    path = Path(os.environ.get('EASTMONEY_WATCHLIST_PATH', 'config/eastmoney_watchlist.yaml'))
    config = yaml.safe_load(path.read_text(encoding='utf-8'))
    if not isinstance(config, dict) or not isinstance(config.get('companies'), list):
        raise ValueError('Invalid Eastmoney watchlist')
    for key, low, high in [('page_size', 1, 100), ('max_pages', 1, 10), ('lookback_days', 1, 14)]:
        if type(config.get(key)) is not int or not low <= config[key] <= high:
            raise ValueError('Invalid Eastmoney setting: ' + key)
    interval = config.get('page_interval_seconds', 1)
    if not isinstance(interval, (int, float)) or not 0 <= interval <= 10:
        raise ValueError('Invalid Eastmoney page interval')
    seen = set()
    for company in config['companies']:
        if (not isinstance(company, dict)
                or not re.fullmatch(r'eastmoney-[a-z0-9-]+', str(company.get('id', '')))
                or company['id'] in seen
                or not isinstance(company.get('quote_code'), str)
                or not re.fullmatch(r'(?:0|1|105)\.[A-Z0-9]+', str(company.get('quote_code', '')))):
            raise ValueError('Invalid or duplicate Eastmoney company')
        seen.add(company['id'])
    return config


def decode_page(text, page_index):
    """Strict JSON/JSONP parsing; never execute JavaScript or accept other types."""
    raw = text.strip()
    if not raw.startswith('{'):
        match = re.fullmatch(r'[A-Za-z_$][\w$]*\s*\((.*)\)\s*;?', raw, re.S)
        if not match:
            raise ValueError('Invalid Eastmoney JSON/JSONP')
        raw = match.group(1)
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get('code') != 1:
        raise ValueError('Eastmoney did not return a successful stock news response')
    body = data.get('data')
    if not isinstance(body, dict) or not isinstance(body.get('list'), list):
        raise ValueError('Eastmoney stock news list missing')
    if body.get('page_index') != page_index:
        raise ValueError('Eastmoney pagination ignored or returned the wrong page')
    return body['list']


def parse_article(row):
    if not isinstance(row, dict) or 'Np_dst' not in row:
        raise ValueError('Eastmoney article type missing')
    if row['Np_dst'] != 'CMS':
        return None  # Exclude CFH/community content even if cfh=0 is ignored.
    code = str(row.get('Art_Code', ''))
    if not re.fullmatch(r'\d{14,24}', code):
        raise ValueError('Eastmoney CMS article identifier missing/invalid')
    title = clean_text(row.get('Art_Title'))
    if not title:
        raise ValueError('Eastmoney CMS article title empty')
    stamp = datetime.strptime(row.get('Art_ShowTime', ''), '%Y-%m-%d %H:%M:%S').replace(tzinfo=SHANGHAI)
    return ParsedRSSItem(title=title, url=f'https://finance.eastmoney.com/a/{code}.html',
                         published_at=stamp.isoformat(), guid='eastmoney:cms:' + code)


def fetch_stock_news(feed_id, session, timeout, *, now=None, config=None):
    config = load_watchlist() if config is None else config
    company = next((c for c in config['companies'] if c['id'] == feed_id), None)
    if company is None:
        raise ValueError('Eastmoney feed missing from watchlist: ' + feed_id)
    now = now or datetime.now(SHANGHAI)
    cutoff = now - timedelta(days=config['lookback_days'])
    items, seen = [], set()
    for page in range(1, config['max_pages'] + 1):
        if page > 1:
            time.sleep(config.get('page_interval_seconds', 1))
        response = session.get(ENDPOINT, timeout=timeout, params={
            'cfh': 0, 'client': 'web', 'mTypeAndCode': company['quote_code'],
            'type': 1, 'pageSize': config['page_size'], 'pageIndex': page,
        }, headers={'Referer': 'https://quote.eastmoney.com/'})
        response.raise_for_status()
        rows = decode_page(response.text, page)
        parsed = [item for row in rows if (item := parse_article(row)) is not None]
        if any(datetime.fromisoformat(i.published_at) > now + timedelta(minutes=10) for i in parsed):
            raise ValueError('Eastmoney publication time is unexpectedly in the future')
        fresh_ids = {i.guid for i in parsed} - seen
        if parsed and not fresh_ids:
            raise ValueError('Eastmoney repeated a page; incremental coverage is uncertain')
        for item in parsed:
            if item.guid not in seen and datetime.fromisoformat(item.published_at) >= cutoff:
                items.append(item)
            seen.add(item.guid)
        # Endpoint returns newest first. Scan the complete returned page before stopping.
        if (len(rows) < config['page_size'] or
                any(datetime.fromisoformat(i.published_at) < cutoff for i in parsed)):
            break
    else:
        # Preserve current news while making the bounded historical coverage explicit.
        print(f'[Eastmoney WARNING] {feed_id}: reached {config["max_pages"]} pages; '
              'lookback window may be incomplete')
    return sorted(items, key=lambda item: item.published_at, reverse=True)
