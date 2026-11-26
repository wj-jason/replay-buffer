#!/usr/bin/env bash
# Scheduled entry point: load new hand histories, append output to data/ingest.log.
set -u
repo="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$repo/data"
{
  echo "--- $(date -Iseconds)"
  "$HOME/miniconda3/envs/replay-buffer/bin/replay-buffer-ingest" -q
} >> "$repo/data/ingest.log" 2>&1
