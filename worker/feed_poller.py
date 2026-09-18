"""
Feed-poller job: the canonical idempotent batch worker.

Polls a JSON/Atom feed on a schedule, emits only unseen items, and records
each item with a natural key so re-delivery is a no-op.

Two idempotency mechanisms, both proven in production:

  1. Conditional fetch — ETag / Last-Modified are cached per feed URL and
     sent back as If-None-Match / If-Modified-Since. A 304 means "nothing
     new" and the run exits without touching the store.
  2. Store-side dedup — items carry a natural key (here: `id`); the insert
     is INSERT ... ON CONFLICT DO NOTHING (sqlite) / upsert (postgres), so
     processing the same item twice changes nothing.

The production-shaped version caches validators in Postgres and enqueues to SQS;
this example uses a local sqlite file so it runs anywhere.
"""
import json
import logging
import os
import sqlite3
import urllib.request
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

DB_PATH = os.environ.get("JOB_DB_PATH", "/tmp/feed_job.sqlite")
USER_AGENT = os.environ.get("JOB_USER_AGENT", "kita-batch-poller/1.0 (demo)")


class FeedPollerJob:
    """Poll `feed_url`, return items not seen before."""

    name = "feed-poller"

    def __init__(self, feed_url: str, db_path: str = DB_PATH):
        self.feed_url = feed_url
        self.db_path = db_path
        self._init_db()

    # -- store -----------------------------------------------------------

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS seen_items (
                                item_key TEXT PRIMARY KEY,
                                seen_at  TEXT DEFAULT (datetime('now')))""")
            conn.execute("""CREATE TABLE IF NOT EXISTS feed_validators (
                                feed_url      TEXT PRIMARY KEY,
                                etag          TEXT,
                                last_modified TEXT,
                                updated_at    TEXT DEFAULT (datetime('now')))""")

    def _get_validators(self) -> Dict[str, Optional[str]]:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT etag, last_modified FROM feed_validators WHERE feed_url = ?",
                (self.feed_url,)).fetchone()
        return {"etag": row[0] if row else None,
                "last_modified": row[1] if row else None}

    def _store_validators(self, etag: Optional[str],
                          last_modified: Optional[str]) -> None:
        if not etag and not last_modified:
            return
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""INSERT INTO feed_validators (feed_url, etag, last_modified)
                            VALUES (?, ?, ?)
                            ON CONFLICT (feed_url) DO UPDATE SET
                              etag = excluded.etag,
                              last_modified = excluded.last_modified,
                              updated_at = datetime('now')""",
                         (self.feed_url, etag, last_modified))

    def _mark_seen(self, keys: List[str]) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany(
                "INSERT INTO seen_items (item_key) VALUES (?) ON CONFLICT DO NOTHING",
                [(k,) for k in keys])

    def _filter_unseen(self, keys: List[str]) -> List[str]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT item_key FROM seen_items WHERE item_key IN "
                f"({','.join('?' * len(keys))})", keys).fetchall()
        seen = {r[0] for r in rows}
        return [k for k in keys if k not in seen]

    # -- fetch -----------------------------------------------------------

    def fetch(self) -> List[Dict[str, Any]]:
        validators = self._get_validators()
        headers = {"User-Agent": USER_AGENT}
        if validators["etag"]:
            headers["If-None-Match"] = validators["etag"]
        if validators["last_modified"]:
            headers["If-Modified-Since"] = validators["last_modified"]

        req = urllib.request.Request(self.feed_url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                if resp.status == 304:
                    logger.info("📭 304 Not Modified — nothing new")
                    return []
                self._store_validators(resp.headers.get("ETag"),
                                       resp.headers.get("Last-Modified"))
                body = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 304:
                logger.info("📭 304 Not Modified — nothing new")
                return []
            raise

        items = self._parse(body)
        keys = [str(i.get("id")) for i in items if i.get("id") is not None]
        unseen_keys = set(self._filter_unseen(keys))
        new_items = [i for i in items if str(i.get("id")) in unseen_keys]
        logger.info(f"📥 {len(items)} fetched, {len(new_items)} new")
        return new_items

    def _parse(self, body: str) -> List[Dict[str, Any]]:
        """Parse the feed body into item dicts with at least an `id` key."""
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            return []
        if isinstance(data, dict):
            for key in ("items", "entries", "results", "data"):
                if isinstance(data.get(key), list):
                    return data[key]
            return []
        return data if isinstance(data, list) else []

    # -- process ----------------------------------------------------------

    def process(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        for item in items:
            self.handle(item)
        self._mark_seen([str(i.get("id")) for i in items if i.get("id")])
        return {"processed": len(items)}

    def handle(self, item: Dict[str, Any]) -> None:
        """Do the actual work for one item. Override this."""
        logger.info(f"⚙️ {json.dumps(item)[:120]}")


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)
    url = sys.argv[1] if len(sys.argv) > 1 else "https://example.com/feed.json"
    job = FeedPollerJob(url)
    print(json.dumps({"fetched": len(job.fetch())}))
