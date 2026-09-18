"""
Minimal shared-lib surface for batch workers.

In larger deployments `common/` holds database pooling, config, mail,
feature flags, auth, rate limiting, and shared services — copied into every
worker image by the Dockerfile. This repo keeps the two pieces every worker
actually needs:

  errors.py   ServiceError hierarchy (verbatim from source): services raise
              these, the router/handler maps them to responses.
  run.py      run_once(): the non-Lambda entry — sets up logging, runs the
              handler, prints the result JSON. Used by box-cron.

Database: the production DatabaseManager is a psycopg2 ThreadedConnectionPool
reading PgBouncer config from SSM, with DB_USER_TYPE selecting
readonly/readwrite/admin credentials (least privilege). That is AWS-shaped;
for the kit, point workers at DATABASE_URL with your own pool. The pattern
to keep: one pool per process, credential chosen by role, never hardcoded.
"""
import json
import logging
import sys


def run_once(handler, event=None):
    """Run a Lambda-style handler from cron/systemd/manual invocation."""
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    result = handler(event or {}, None)
    print(json.dumps(result, default=str, indent=2))
    status = result.get("statusCode", 200)
    sys.exit(0 if status < 400 else 1)
