# Sourced by ingest.sh and gui.sh: find_command <name> prints the path of a replay-buffer
# console script. Looks at, in order: $REPLAY_BUFFER_BIN (a folder), PATH, a conda env
# named "replay-buffer" under the usual conda installs, then the repo's .venv.
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
log_dir="${XDG_DATA_HOME:-$HOME/.local/share}/replay-buffer"

find_command() {
  local name="$1" base
  if [ -n "${REPLAY_BUFFER_BIN:-}" ] && [ -x "$REPLAY_BUFFER_BIN/$name" ]; then
    echo "$REPLAY_BUFFER_BIN/$name"; return
  fi
  if command -v "$name" >/dev/null 2>&1; then command -v "$name"; return; fi
  local bases=()
  if command -v conda >/dev/null 2>&1; then bases+=("$(conda info --base 2>/dev/null)"); fi
  bases+=("$HOME/miniconda3" "$HOME/miniforge3" "$HOME/mambaforge" "$HOME/anaconda3")
  for base in "${bases[@]}"; do
    if [ -x "$base/envs/replay-buffer/bin/$name" ]; then echo "$base/envs/replay-buffer/bin/$name"; return; fi
  done
  if [ -x "$repo/.venv/bin/$name" ]; then echo "$repo/.venv/bin/$name"; return; fi
  echo "$name not found; set REPLAY_BUFFER_BIN to its folder or install the package" >&2
  return 1
}
