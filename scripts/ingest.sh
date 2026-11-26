#!/usr/bin/env bash
# Scheduled entry point: import new hand histories.
# Output is appended to ingest.log next to the default database
# ($XDG_DATA_HOME/replay-buffer, i.e. ~/.local/share/replay-buffer).
#
# Finds replay-buffer-ingest by, in order: $REPLAY_BUFFER_INGEST, PATH, a conda env named
# "replay-buffer" under the usual conda installs, then the repo's .venv.
set -u
repo="$(cd "$(dirname "$0")/.." && pwd)"

find_ingest() {
  if [ -n "${REPLAY_BUFFER_INGEST:-}" ]; then echo "$REPLAY_BUFFER_INGEST"; return; fi
  if command -v replay-buffer-ingest >/dev/null 2>&1; then command -v replay-buffer-ingest; return; fi
  local bases=()
  if command -v conda >/dev/null 2>&1; then bases+=("$(conda info --base 2>/dev/null)"); fi
  bases+=("$HOME/miniconda3" "$HOME/miniforge3" "$HOME/mambaforge" "$HOME/anaconda3")
  for base in "${bases[@]}"; do
    if [ -x "$base/envs/replay-buffer/bin/replay-buffer-ingest" ]; then
      echo "$base/envs/replay-buffer/bin/replay-buffer-ingest"; return
    fi
  done
  if [ -x "$repo/.venv/bin/replay-buffer-ingest" ]; then echo "$repo/.venv/bin/replay-buffer-ingest"; return; fi
  return 1
}

log_dir="${XDG_DATA_HOME:-$HOME/.local/share}/replay-buffer"
mkdir -p "$log_dir"
{
  echo "--- $(date -Iseconds)"
  if ingest="$(find_ingest)"; then
    "$ingest" -q
  else
    echo "replay-buffer-ingest not found; set REPLAY_BUFFER_INGEST or install the package"
    exit 1
  fi
} >> "$log_dir/ingest.log" 2>&1
