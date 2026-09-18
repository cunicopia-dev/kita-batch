"""
Minimal working example: prove the idempotency contract end to end.

Spins up a local HTTP feed (with ETag support), runs the poller twice:
  run 1 -> 304-free fetch, 3 new items processed
  run 2 -> ETag match -> 304 -> 0 items (conditional fetch)
  run 3 -> feed changed (new ETag), 1 of 4 items already seen -> 3 new
         (store-side dedup)

Run:  python example/hello_worker.py   (stdlib only)
"""
import json
import logging
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from worker.feed_poller import FeedPollerJob

logging.basicConfig(level=logging.WARNING)

ITEMS_V1 = [{"id": i, "title": f"item {i}"} for i in (1, 2, 3)]
ITEMS_V2 = ITEMS_V1 + [{"id": 4, "title": "item 4"}]
STATE = {"items": ITEMS_V1, "etag": '"v1"'}


class FeedHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("If-None-Match") == STATE["etag"]:
            self.send_response(304)
            self.end_headers()
            return
        body = json.dumps({"items": STATE["items"]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("ETag", STATE["etag"])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def main():
    server = HTTPServer(("127.0.0.1", 0), FeedHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/feed"
    db = "/tmp/hello_worker.sqlite"
    Path(db).unlink(missing_ok=True)

    job = FeedPollerJob(url, db_path=db)

    run1 = job.fetch()
    print(f"run 1: {len(run1)} new -> processing")
    job.process(run1)

    run2 = FeedPollerJob(url, db_path=db).fetch()
    print(f"run 2: {len(run2)} new (304, conditional fetch worked)")

    STATE["items"], STATE["etag"] = ITEMS_V2, '"v2"'
    run3 = FeedPollerJob(url, db_path=db).fetch()
    print(f"run 3: {len(run3)} new (store dedup: item 4 only, "
          f"ids={[i['id'] for i in run3]})")
    job.process(run3)

    server.shutdown()
    assert len(run1) == 3 and len(run2) == 0 and [i["id"] for i in run3] == [4]
    print("OK: idempotent across re-poll and re-delivery")


if __name__ == "__main__":
    main()
