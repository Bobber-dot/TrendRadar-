"""Title/link + timestamp rendering. Consumes filtered data; never fetches or sends.

Deduplication is within one report. Durable delivery requires a separate outbox.
"""
from datetime import datetime
from html import unescape
import re
from urllib.parse import quote, urlsplit, urlunsplit, parse_qsl, urlencode
from zoneinfo import ZoneInfo

from .batch import split_to_byte_chunks


def _url_key(url):
    """Strip known tracking parameters, preserving article identifiers."""
    try:
        parts = urlsplit(url)
        params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                  if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}]
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path,
                           urlencode(params), ""))
    except ValueError:
        return url


def _timestamp(item, kind, now, timezone):
    published = item.get("published_at")
    if published:
        try:
            parsed = datetime.fromisoformat(str(published).replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return parsed.astimezone(ZoneInfo(timezone)).strftime("%m-%d %H:%M") + " 发布"
        except (ValueError, TypeError):
            pass
    display = str(item.get("time_display") or "").strip()
    if display:
        return display + (" 发布" if kind == "rss" else " 发现")
    return now.strftime("%m-%d %H:%M") + " 采集"


def compact_batches(report_data, *, rss_items=None, rss_new_items=None,
                    standalone_data=None, region_order=None, show_new_section=True,
                    max_bytes=1600, timezone="Asia/Shanghai", get_time_func=None):
    """No statistics, footers or empty alerts; retain upstream RSS time_display.

    Publication time and first observation time are different. Never label the
    rendering time as publication time when the source supplies no timestamp.
    """
    if max_bytes < 128:
        raise ValueError("Compact message byte limit must be at least 128")
    now = get_time_func() if get_time_func else datetime.now(ZoneInfo(timezone))
    if now.tzinfo is not None:
        now = now.astimezone(ZoneInfo(timezone))
    entries = []

    def add(groups, kind, field="titles"):
        for group in groups or []:
            entries.extend((item, kind) for item in group.get(field, []))

    for region in region_order if region_order is not None else ["hotlist", "rss", "new_items", "standalone"]:
        if region == "hotlist":
            add(report_data.get("stats"), "hotlist")
        elif region == "rss":
            add(rss_items, "rss")
        elif region == "new_items" and show_new_section:
            add(report_data.get("new_titles"), "hotlist")
            add(rss_new_items, "rss")
        elif region == "standalone" and standalone_data:
            add(standalone_data.get("platforms"), "hotlist", "items")
            add(standalone_data.get("rss_feeds"), "rss", "items")

    batches, current, seen = [], "", set()
    for item, kind in entries:
        title = " ".join(unescape(str(item.get("title") or "")).split())
        if not title:
            continue
        url = str(item.get("url") or item.get("mobile_url") or "").strip()
        key = ("url", _url_key(url)) if url else ("title", title.casefold())
        if key in seen:
            continue
        seen.add(key)
        stamp = _timestamp(item, kind, now, timezone)
        escaped = re.sub(r"([\\\[\]`*_~|<>])", r"\\\1", title).replace("@", "@\u200b")
        safe_url = quote(url, safe=":/?&=;%#+,-._~!$")
        linked = f"[{escaped}](<{safe_url}>)" if url.startswith(("https://", "http://")) else escaped
        line = f"{linked} · {stamp}"
        candidate = current + ("\n\n" if current else "") + line
        if len(candidate.encode("utf-8")) <= max_bytes:
            current = candidate
            continue
        if current:
            batches.append(current)
            current = ""
        if len(line.encode("utf-8")) <= max_bytes:
            current = line
        else:
            # Very long articles use plain text; preserve the entire title and URL.
            suffix = f" · {stamp}"
            plain = escaped + ("\n" + safe_url if url else "")
            chunks = split_to_byte_chunks(plain, max_bytes - len(suffix.encode("utf-8")))
            batches.extend(chunk + suffix for chunk in chunks)
    if current:
        batches.append(current)
    return batches
