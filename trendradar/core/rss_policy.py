"""Explicit, feed-ID-scoped inclusion for requested primary-source subscriptions."""
import os
from pathlib import Path

import yaml


def load_source_groups():
    path = Path(os.environ.get(
        "RSS_SOURCE_POLICY_PATH",
        str(Path(__file__).resolve().parents[2] / "config" / "rss_source_policy.yaml"),
    ))
    if not path.exists():
        return []
    config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    groups, seen = [], set()
    for entry in config.get("include_sources", []):
        feed_id = entry["id"]
        if not isinstance(feed_id, str) or not feed_id.strip() or feed_id in seen:
            raise ValueError("RSS inclusion policy requires unique nonempty feed IDs")
        seen.add(feed_id)
        groups.append({
            "required": [], "normal": [], "source_id": feed_id,
            "group_key": "source:" + feed_id,
            "display_name": entry.get("name", feed_id), "max_count": 0,
        })
    return groups
