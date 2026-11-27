# replay-buffer

A local dashboard for reviewing your own PokerStars on FanDuel hands. It reads the hand histories the client saves, keeps them in a SQLite database on your PC, and shows results, graphs and a hand replayer in the browser. It's for review only: no HUD, and nothing appears on the tables.

## Install

```bash
conda env create -f environment.yml
conda activate replay-buffer
uv pip install -e ".[gui,dev]"
```

Then, from WSL, register the two Windows scheduled tasks. One watches the hand-history folder and imports each new hand within about 5 seconds; the other starts the dashboard when you log in.

```bash
powershell.exe -ExecutionPolicy Bypass -File scripts/schedule.ps1
powershell.exe -ExecutionPolicy Bypass -File scripts/schedule.ps1 -Gui
```

Open **http://localhost:8501** and bookmark it. To start the dashboard by hand instead, run `replay-buffer-gui`.

## Using the dashboard

The layout follows PokerTracker's View Stats. The **sidebar** filters apply to every tab: game (cash or tournament), player, stakes, date, position, showdown and result. With **Live updates** on, the page reloads by itself within about 10 seconds of a new hand being imported; turn it off to keep the page still. **Import now** imports straight away (useful if the watcher isn't running), and any file that fails to import is listed under it.

- **Results:** PokerTracker's overview. Key figures sit top left, the winnings graph top right (net won, plus all-in adjusted in gold), and a grid below it. The grid groups by stake, position, session or date, tints rows green or red by result, and ends with a total row. **Basic** shows hands and sessions won, Won $, bb/100 and $/100; **Advanced** shows VPIP, PFR, 3Bet, WTSD%, W$SD%, W$WSF% and AFq (hover a header for its definition). Pick a row to list its hands, then pick a hand to replay it.
- **Graphs:** PokerTracker's winnings graph, in dollars or big blinds: net won (green), all-in adjusted winnings (gold), showdown winnings (blue) and non-showdown winnings (red), with a box of key figures beside it. All-in adjusted counts each all-in pot by your equity when the money went in, rather than by who won it. Below that is bb/100 by position.
- **Hands:** every hand, oldest first so new ones arrive at the bottom, with your actions on each street (F fold, X check, C call, B bet, R raise). Pick one to replay it on a table: stacks and bets in big blinds or dollars, the pot and board in the middle, and an action bar grouped by street. Step with Back/Next, the ← → keys or Home/End, or click any action to jump to it. Beside the table, the hand history is written out in PokerStars' text format, but only up to the current action, so it never gives away what happens next. **Cards: Hide** does the same on the table, showing opponents' cards only at the showdown; the choice is remembered. To link straight to a hand, use `/hands?hand=<gamecode>`.

## Settings

Nothing needs configuring: it finds your accounts under `%LOCALAPPDATA%\PokerStars on FanDuel CA\data\<screen name>\History\Data`, uses your PC's timezone, and keeps the database and logs in `~/.local/share/replay-buffer/`. `replay-buffer-config` shows what it found. To override anything, create `~/.config/replay-buffer/config.toml`:

```toml
screen_names = ["myname"]                  # only these accounts
history_roots = ["/path/to/History/Data"]  # skip detection
timezone = "America/Toronto"
db = "~/poker/hands.sqlite"
```

To remove the scheduled tasks, run `schedule.ps1 -Remove` and `schedule.ps1 -Gui -Remove`.

## Development

Checks: `pytest`, `ruff check .`, `ruff format --check .`, `mypy` (run `pre-commit install` once).

- `parse.py`: XML to the `model.py` dataclasses. Amounts are in cents. An unknown tag or action code is an error, so format changes get noticed.
- `replay.py`, `derive.py`, `validate.py`: replay the actions (chips added, all-ins, the uncalled bet that comes back), work out positions and stats, and check that everything adds up.
- `db.py`, `ingest.py`: the schema, and an import that only reads changed files and writes nothing from a file that fails.
- `stats.py`, `app.py`, `replayer.py`: the queries, the Streamlit dashboard, and the hand replayer (table states built in Python, drawn in the browser).

The scheduled task runs `replay-buffer-ingest --watch`, which polls the folders every 5 seconds. It polls because WSL isn't told when Windows programs change files under `/mnt/c`. `replay-buffer-ingest` without `--watch` imports once, and `replay-buffer-check` parses and checks files without writing anything; both are handy for debugging.
