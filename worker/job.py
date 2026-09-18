"""
The JOB FRAMEWORK: one scheduled worker.

Every kita-batch worker has the same shape:

    worker/
      lambda_function.py     <- entry: init, run, report, raise-or-swallow
      job.py                 <- the unit of work (this file's Job contract)
      services/              <- domain logic
      requirements.txt
    common/                  <- shared lib copied into every worker image
    Dockerfile.<worker>      <- identical except ARG FUNCTION_DIR

Two scheduling flavors were in use:
  1. EventBridge cron -> Lambda (per-schedule event payloads)
  2. Box cron: crontab.txt entries sourcing cron_functions.sh, one log file
     per job, job-name-as-command functions.

This kit demonstrates flavor-agnostic structure: lambda_function.py works
under EventBridge, and the same module runs under plain cron (see __main__).
"""
import json
import logging
import os
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class Job:
    """One idempotent unit of batch work.

    Subclass and implement fetch() and process(). The base gives you:

    - run(): fetch -> process -> report, with timing and error policy.
    - should_run(): gate (e.g. business-day check, feature flag) so the
      schedule can fire cheaply and the job can no-op fast.
    - Idempotency contract: fetch() must return only unseen items and
      process() must tolerate re-delivery. The two canonical mechanisms
      from the source system:
        * conditional fetch — cache ETag/Last-Modified per source, send
          If-None-Match/If-Modified-Since, skip on 304;
        * DB-side dedup — natural key with ON CONFLICT DO NOTHING on insert,
          so a duplicate delivery is a no-op, not an error.
    """

    name = "base-job"

    def should_run(self) -> bool:
        """Cheap pre-gate. Return False to no-op before touching the network."""
        return True

    def fetch(self) -> list:
        """Return new work items. Must be safe to call repeatedly."""
        raise NotImplementedError

    def process(self, items: list) -> Dict[str, Any]:
        """Handle the items. Must tolerate re-delivery of the same item."""
        raise NotImplementedError

    def run(self, dry_run: bool = False) -> Dict[str, Any]:
        started = time.time()
        if not self.should_run():
            return {"success": True, "skipped": True, "job": self.name}

        items = self.fetch()
        logger.info(f"📥 {self.name}: fetched {len(items)} items")
        if dry_run:
            return {"success": True, "dry_run": True, "job": self.name,
                    "fetched": len(items)}

        result = self.process(items) or {}
        result.update({
            "success": True, "job": self.name,
            "fetched": len(items),
            "elapsed_ms": int((time.time() - started) * 1000),
        })
        return result


def make_handler(job: Job, *, raise_on_failure: bool = False):
    """Build a Lambda handler around a Job.

    raise_on_failure=True is for SQS-triggered workers: raising lets SQS
    retry and eventually DLQ the message. For pure cron workers, return the
    error payload instead (the schedule will fire again anyway).
    """
    def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
        dry_run = bool((event or {}).get("dry_run", False))
        logger.info(f"🚀 Job started: {job.name} (dry_run={dry_run})")
        try:
            result = job.run(dry_run=dry_run)
            logger.info(f"✅ {job.name}: {result.get('fetched', 0)} fetched, "
                        f"{result.get('elapsed_ms', 0)}ms")
            return {"statusCode": 200, "body": json.dumps(result, default=str)}
        except Exception as e:
            logger.exception(f"❌ {job.name} failed: {e}")
            if raise_on_failure:
                raise
            return {"statusCode": 500,
                    "body": json.dumps({"success": False, "job": job.name,
                                        "error": str(e)})}
    return lambda_handler


# Plain-cron entry: `python job.py` runs the job once, now.
# For Lambda, wrap with make_handler() in lambda_function.py.
if __name__ == "__main__":
    import sys
    print(json.dumps({"error": "wire a Job subclass here, e.g. "
                               "handler = make_handler(MyJob())"}))
    sys.exit(2)
