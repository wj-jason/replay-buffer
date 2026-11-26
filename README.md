# replay-buffer

Parses PokerStars on FanDuel (iPoker XML) hand histories into a SQLite database, for reviewing your own hands. It's for review only: no HUD, nothing runs while you play.

## Setup

```bash
conda env create -f environment.yml
conda activate replay-buffer
uv pip install -e ".[dev]"
pre-commit install
```

## Use

```bash
replay-buffer-check                    # parse and check every cash session file
replay-buffer-check --view tournament  # tournaments folder
replay-buffer-check path/to/*.xml -v   # specific files, one line per hero hand
```

Where the files live and which subfolder each view reads are set in `configs/sources.toml`.

## Layout

- `replay_buffer/parse.py`: XML → `model.py` dataclasses. Amounts are in cents, cards look like `As`. Anything the parser doesn't recognise is an error.
- `replay_buffer/replay.py`: walks the actions to get chips added, street totals, all-ins and the uncalled bet that was returned.
- `replay_buffer/derive.py`: positions, net, showdown, VPIP/PFR/3-bet.
- `replay_buffer/validate.py`: consistency checks (pot totals, stack continuity, session totals).
