# kita-batch

The batch/job framework of the kita fleet (Keith's Information Technology Architecture):
one shape for every scheduled worker, idempotent by contract, deployable as an
AWS Lambda or a plain box-cron script.

## What it is

A small framework for batch workers with two hard guarantees baked in:

- **Fetch must be safe to repeat; process must tolerate re-delivery.**
- **Schedule fires cheaply, job no-ops fast.**

Every worker is a `Job` subclass: `fetch()` → `process()` → report, behind a
`should_run()` gate. The same module runs under EventBridge → Lambda and under
plain cron.

## Layout

```
worker/
  job.py             Job base class: fetch/process/run, should_run() gate,
                     make_handler() (Lambda wrapper, raise-or-return policy)
  feed_poller.py     Canonical idempotent poller: ETag/304 conditional fetch
                     + natural-key store dedup (sqlite here; postgres in prod)
  lambda_function.py Wiring: env -> Job -> handler; also runs under plain cron
  requirements.txt   Worker deps (stdlib only out of the box)
common/
  errors.py          ServiceError hierarchy: typed errors with client-safe
                     messages and HTTP status mapping
  run.py             run_once(): cron/systemd entry for a Lambda-style handler
cron/
  crontab.example    Box-cron flavor: one log file per job
  cron_functions.sh  Job-name-as-command functions sourced by crontab lines
Dockerfile.worker    One shape for all workers; only FUNCTION_DIR changes
example/
  hello_worker.py    Proves idempotency end-to-end (stdlib only)
```

## Quickstart

Prove the idempotency contract (no deps, no AWS):

```bash
python3 example/hello_worker.py
```

Expected:

```
run 1: 3 new -> processing
run 2: 0 new (304, conditional fetch worked)
run 3: 1 new (store dedup: item 4 only, ids=[4])
OK: idempotent across re-poll and re-delivery
```

## New job

```python
from worker.feed_poller import FeedPollerJob

class MyJob(FeedPollerJob):
    name = "my-job"

    def handle(self, item):
        ...  # your per-item work here

    def should_run(self):
        return True  # gate cheaply: feature flag, business hours, etc.
```

Register in `worker/lambda_function.py`:

```python
handler = make_handler(MyJob(feed_url), raise_on_failure=RAISE_ON_FAILURE)
```

## Deploy: Lambda flavor

```bash
docker build --build-arg FUNCTION_DIR=feed_poller -f Dockerfile.worker -t kita-batch-worker .
# push to ECR, create Lambda from the image, schedule via EventBridge cron.
# The event carries job params: {"feed_url": "...", "dry_run": true}
```

## Deploy: cron flavor

```bash
cp -r . "$HOME/kita-batch"
cp cron/cron_functions.sh "$HOME/cron_functions.sh"
crontab cron/crontab.example   # edit paths first
```

Crontab lines source the functions file; one log per job:

```
* * * * * . $HOME/cron_functions.sh; feed-poller >> $HOME/logs/feed-poller.log 2>&1
```

## Environment

| Variable           | Default                              | Purpose                                        |
|--------------------|--------------------------------------|------------------------------------------------|
| `FEED_URL`         | `https://example.com/feed.json`      | Feed polled by the example worker              |
| `JOB_DB_PATH`      | `/tmp/feed_job.sqlite`               | sqlite store: seen-item keys + ETag validators |
| `JOB_USER_AGENT`   | `kita-batch-poller/1.0 (demo)`       | User-Agent sent on feed fetches                |
| `RAISE_ON_FAILURE` | `false`                              | `true` = raise (SQS retry → DLQ); `false` = return error payload (cron) |
| `DATABASE_URL`     | —                                    | Your own DB for production workers (bring your pool) |

Secrets are never in this repo. Shapes only: pass credentials via env vars or
your secret manager; the framework reads config from the environment.

## Design rules baked in

- **Conditional fetch** (ETag/Last-Modified → 304) avoids work when nothing changed.
- **Natural-key dedup** (`ON CONFLICT DO NOTHING`) makes duplicate deliveries no-ops, not errors.
- **`should_run()` gates before any network I/O** — the schedule fires cheaply, the job no-ops fast.
- **Raise for SQS, return for cron.** SQS-triggered workers raise so the message retries into the DLQ; cron workers return the error payload — the schedule fires again anyway.
- **One Dockerfile, one common lib.** Workers differ by `FUNCTION_DIR` only; shared code is copied in at build time.
- **Errors are typed.** `ServiceError` subclasses map to HTTP statuses with client-safe messages; internals stay in CloudWatch.

## Production notes

- The example uses sqlite for validators + dedup. In production, point at Postgres: same tables, `ON CONFLICT` upserts, one connection pool per process.
- Credential selection by role (readonly / readwrite / admin) via a `DB_USER_TYPE`-style env var keeps least privilege without code changes.
- For SQS-triggered workers, set `RAISE_ON_FAILURE=true` so failures retry into the DLQ instead of being swallowed.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
If you build on kita-batch, keep the NOTICE with your copy.

kita-batch is part of [kita](https://github.com/cunicopia-dev/kita), a kit of small parts for building micro-SaaS.
