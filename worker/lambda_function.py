"""
Lambda entry for the feed-poller worker.

EventBridge schedule -> {"feed_url": "...", "dry_run": false}
SQS trigger (optional) -> raise on failure so the message retries -> DLQ.
"""
import logging
import os

try:  # package import: python -m worker.lambda_function
    from .feed_poller import FeedPollerJob
    from .job import make_handler
except ImportError:  # top-level import: FEED_URL=... python worker/lambda_function.py
    from feed_poller import FeedPollerJob
    from job import make_handler

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")

FEED_URL = os.environ.get("FEED_URL", "https://example.com/feed.json")

# SQS-triggered workers raise so the message retries into the DLQ;
# pure-cron workers return the error payload instead.
RAISE_ON_FAILURE = os.environ.get("RAISE_ON_FAILURE", "false").lower() == "true"


def lambda_handler(event, context):
    feed_url = (event or {}).get("feed_url") or FEED_URL
    handler = make_handler(FeedPollerJob(feed_url),
                           raise_on_failure=RAISE_ON_FAILURE)
    return handler(event, context)


# Plain-cron entry: `FEED_URL=... python lambda_function.py`
if __name__ == "__main__":
    import json
    print(json.dumps(lambda_handler({"dry_run": True}, None), indent=2,
                     default=str))
