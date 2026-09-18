#!/bin/bash
# cron_functions.sh — sourced by crontab lines; each function is one job.
# Pattern from production: job-name-as-command, env set here, per-job logs
# in the crontab line itself.

KIT_DIR="$HOME/kita-batch"
export FEED_URL="${FEED_URL:-https://example.com/feed.json}"
export JOB_DB_PATH="$HOME/.kita-batch/feed_job.sqlite"
mkdir -p "$(dirname "$JOB_DB_PATH")" "$HOME/logs"

feed-poller() {
  cd "$KIT_DIR/worker" || return 1
  python3 lambda_function.py
}

feed-poller-dryrun() {
  cd "$KIT_DIR/worker" || return 1
  python3 -c "
import json, lambda_function
print(json.dumps(lambda_function.lambda_handler({'dry_run': True}, None), default=str))
"
}
