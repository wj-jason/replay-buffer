#!/usr/bin/env bash
# Scheduled entry point: import new hand histories.
# Output is appended to ingest.log next to the default database
# ($XDG_DATA_HOME/replay-buffer, i.e. ~/.local/share/replay-buffer).
set -u
source "$(dirname "$0")/find-command.sh"
mkdir -p "$log_dir"
{
  echo "--- $(date -Iseconds)"
  ingest="$(find_command replay-buffer-ingest)" || exit 1
  "$ingest" -q
} >> "$log_dir/ingest.log" 2>&1
