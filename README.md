# replay-buffer

Parses PokerStars on FanDuel (iPoker XML) hand histories into a SQLite database, for reviewing your own hands. It's for review only: no HUD, nothing runs while you play.

## Setup

```bash
conda env create -f environment.yml
conda activate replay-buffer
uv pip install -e ".[gui,dev]"
pre-commit install
```

## Use

```bash
replay-buffer-check                    # parse and check every cash session file
replay-buffer-check --view tournament  # tournaments folder
replay-buffer-check path/to/*.xml -v   # specific files, one line per hero hand
```

```bash
replay-buffer-ingest                   # load new/changed files from all views
replay-buffer-ingest --view cash --force
replay-buffer-config                   # show what was detected
```

## Configuration

Nothing personal is hard-coded. At run time it finds:

- **Accounts:** every `<screen name>\History\Data` folder under `%LOCALAPPDATA%\PokerStars on FanDuel CA\data\`. From WSL it looks under `/mnt/c/Users/*/AppData/Local/...`. Each file names its own hero.
- **Timezone:** the machine's local timezone. Hand-history times are local.
- **Database:** `~/.local/share/replay-buffer/hands.sqlite`, or `%LOCALAPPDATA%\replay-buffer\` on Windows.

`configs/sources.toml` holds the shipped defaults: the client folder name and the view subfolders. To override anything, create a user config at the path `replay-buffer-config` prints (`~/.config/replay-buffer/config.toml`), or set `$REPLAY_BUFFER_CONFIG`, or pass `--config`:

```toml
screen_names = ["myname"]          # only these accounts
history_roots = ["/path/to/History/Data"]
timezone = "America/Toronto"
db = "~/poker/hands.sqlite"
```

## Dashboard

```bash
replay-buffer-gui   # http://localhost:8501
```

A local Streamlit app that only reads the database. It has three pages:

- **Overview** (`/`): headline stats, winnings over time (all hands, showdown, non-showdown), and results by position and by stake.
- **Hands** (`/hands`): a hand list you can filter. Click a row to replay that hand: step through the actions and watch the board, pot and stacks change. To link straight to a hand, use `/hands?hand=<gamecode>`.
- **Sessions** (`/sessions`): results for each table session.

## Schedule (Windows)

`scripts/schedule.ps1` registers two Task Scheduler jobs that run in WSL with no console window:

- **"replay-buffer ingest"** runs `scripts/ingest.sh` every 15 minutes. Output goes to `ingest.log` next to the database, and each run is also recorded in the `ingest_log` table.
- **"replay-buffer dashboard"** (`-Gui`) runs `scripts/gui.sh` at logon and keeps the dashboard up at http://localhost:8501 until you log off. Output goes to `gui.log`. Refresh the page to see hands from the latest import.

The script works out which WSL distro and path it lives in. Both shell scripts find the console commands by themselves: `$REPLAY_BUFFER_BIN` (a folder), then `PATH`, then a conda env named `replay-buffer`, then `.venv`.

```bash
powershell.exe -ExecutionPolicy Bypass -File scripts/schedule.ps1               # ingest: register / update
powershell.exe -ExecutionPolicy Bypass -File scripts/schedule.ps1 -Remove       # ingest: remove
powershell.exe -ExecutionPolicy Bypass -File scripts/schedule.ps1 -Gui          # dashboard: register / update
powershell.exe -ExecutionPolicy Bypass -File scripts/schedule.ps1 -Gui -Remove  # dashboard: remove
```

## Database

`replay_buffer/db.py` has the full schema. Tables: `sessions`, `hands`, `hand_players`, `actions`, plus `ingested_files` and `ingest_log`. Views: `hero_hands` (one row per hand you played, with `net` and `net_bb`) and `showdowns` (opponents' shown cards). Amounts are in cents. `net = win − bet + uncalled`, because the file's `win` leaves out a returned uncalled bet.

## Layout

- `replay_buffer/parse.py`: XML → `model.py` dataclasses. Amounts are in cents, cards look like `As`. Anything the parser doesn't recognise is an error.
- `replay_buffer/replay.py`: walks the actions to get chips added, street totals, all-ins and the uncalled bet that was returned.
- `replay_buffer/derive.py`: positions, net, showdown, VPIP/PFR/3-bet.
- `replay_buffer/validate.py`: consistency checks (pot totals, stack continuity, session totals).
- `replay_buffer/stats.py`, `replay_buffer/app.py`: queries as DataFrames, and the Streamlit dashboard.
- `replay_buffer/db.py`, `replay_buffer/ingest.py`: schema, plus a loader that reads only changed files and can be re-run safely. One transaction per file; a file that fails is logged and nothing from it is written.
