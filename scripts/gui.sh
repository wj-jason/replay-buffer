#!/usr/bin/env bash
# Logon entry point: run the dashboard (http://localhost:8501) until logoff.
# Stays in the foreground so the scheduled task, and WSL, keep running while it's up.
# Output is appended to gui.log next to the default database.
set -u
source "$(dirname "$0")/find-command.sh"
mkdir -p "$log_dir"
exec >> "$log_dir/gui.log" 2>&1
echo "--- $(date -Iseconds)"
gui="$(find_command replay-buffer-gui)" || exit 1
# Replace an instance that's already running (e.g. after the task was restarted), so the
# dashboard always comes back on port 8501.
pkill -f "[s]treamlit run .*replay_buffer/app.py" && sleep 1
exec "$gui"
