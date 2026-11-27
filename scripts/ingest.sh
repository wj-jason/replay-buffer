#!/usr/bin/env bash
# Scheduled entry point: watch the hand-history folders and import changes as they happen
# (polls every 5 s). Stays in the foreground; the task re-runs it every 15 minutes, which
# is a no-op while it's still running and restarts it if it ever stopped.
# Output is appended to ingest.log next to the default database.
set -u
source "$(dirname "$0")/find-command.sh"
mkdir -p "$log_dir"
exec >> "$log_dir/ingest.log" 2>&1
echo "--- $(date -Iseconds)"
ingest="$(find_command replay-buffer-ingest)" || exit 1
exec "$ingest" --watch -q
