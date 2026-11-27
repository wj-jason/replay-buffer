"""Command line.

Check files without touching the database:

    replay-buffer-check                       # every file in the cash view
    replay-buffer-check --view tournament
    replay-buffer-check tests/fixtures/*.xml -v

Load new or changed files into SQLite (what the scheduled task runs):

    replay-buffer-ingest                      # all views
    replay-buffer-ingest --view cash --force  # re-read every cash file

Dashboard (needs the gui extra):

    replay-buffer-gui
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from replay_buffer.config import describe, load_sources
from replay_buffer.db import connect
from replay_buffer.ingest import FileResult, ingest, watch
from replay_buffer.money import fmt
from replay_buffer.parse import ParseError, parse_file
from replay_buffer.validate import SessionResult, check_session


def check_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Parse and check hand-history files.")
    parser.add_argument("files", nargs="*", type=Path, help="session XML files (default: a view)")
    parser.add_argument("--view", default="cash", help="which folder to read (cash | tournament)")
    parser.add_argument(
        "--config", type=Path, help="user config file (default: see replay-buffer-config)"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="print each hero hand")
    args = parser.parse_args(argv)

    sources = load_sources(args.config)
    files = args.files or sources.files(args.view)
    if not files:
        folders = sources.folders(args.view)
        print(
            f"no {args.view} files in: " + (", ".join(map(str, folders)) or "(no accounts found)")
        )
        print("run replay-buffer-config to see what was detected")
        return

    failed = 0
    for path in files:
        try:
            session = parse_file(path, tz=sources.timezone)
        except ParseError as e:
            print(f"PARSE ERROR {e}")
            failed += 1
            continue
        result = check_session(session)
        _report(path, result, args.verbose)
        failed += not result.ok
    print(f"\n{len(files)} files, {failed} with errors")
    sys.exit(1 if failed else 0)


def _report(path: Path, result: SessionResult, verbose: bool) -> None:
    s = result.session
    hero_hands = [h for h in result.hands if s.hero in h.facts]
    net = sum(h.facts[s.hero].net for h in hero_hands)
    status = "ok" if result.ok else f"{len(result.errors)} ERRORS"
    print(
        f"{path.name}  {s.tablename}  {s.startdate:%Y-%m-%d %H:%M}  "
        f"{len(s.hands)} hands ({len(hero_hands)} with hero)  net {fmt(net)}  {status}"
    )
    for issue in result.all_issues:
        print(f"  {issue}")
    if verbose:
        for h in hero_hands:
            f = h.facts[s.hero]
            cards = " ".join(h.hand.seat_of(s.hero).hole_cards or ("??",))
            board = " ".join(h.hand.board) or "-"
            print(f"    {h.hand.gamecode}  {f.position:<4} {cards:<6} {board:<15} {fmt(f.net):>7}")


def ingest_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Load new or changed hand histories into SQLite.")
    parser.add_argument(
        "--view", action="append", help="limit to a view (repeatable; default: all)"
    )
    parser.add_argument("--db", type=Path, help="database file (default: from the config)")
    parser.add_argument(
        "--config", type=Path, help="user config file (default: see replay-buffer-config)"
    )
    parser.add_argument("--force", action="store_true", help="re-read files even if unchanged")
    parser.add_argument(
        "-q", "--quiet", action="store_true", help="only print errors and the summary"
    )
    parser.add_argument(
        "--watch", action="store_true", help="keep running and import changes as they happen"
    )
    parser.add_argument(
        "--interval", type=float, default=5.0, help="seconds between polls with --watch"
    )
    args = parser.parse_args(argv)

    _setup_logging(logging.WARNING if args.quiet else logging.INFO)
    sources = load_sources(args.config)
    views = args.view or list(sources.views)
    db_path = args.db or sources.db
    con = connect(db_path)
    if args.watch:
        print(f"watching {', '.join(views)} every {args.interval:g}s -> {db_path}", flush=True)
        try:
            watch(con, sources, views, args.interval, report=_report_change)
        except KeyboardInterrupt:
            pass
        finally:
            con.close()
        return
    try:
        summary = ingest(con, sources, views, force=args.force)
    finally:
        con.close()
    print(
        f"{len(summary.files)} files: {summary.count('ok')} loaded, "
        f"{summary.count('unchanged')} unchanged, {summary.count('error')} failed; "
        f"{summary.hands_new} new hands -> {db_path}"
    )
    sys.exit(1 if summary.failed else 0)


def _report_change(f: FileResult) -> None:
    when = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    what = f"{f.hands_new} new hands" if f.status == "ok" else f"FAILED: {f.message}"
    print(f"{when} {f.path.name}: {what}", flush=True)


def config_main(argv: list[str] | None = None) -> None:
    """Print the settings in effect: user config path, timezone, database, accounts found."""
    parser = argparse.ArgumentParser(description="Show detected settings.")
    parser.add_argument("--config", type=Path, help="user config file")
    args = parser.parse_args(argv)
    print(describe(load_sources(args.config)))


def gui_main(argv: list[str] | None = None) -> None:
    """Start the Streamlit dashboard (needs the ``gui`` extra). Extra args go to Streamlit."""
    import subprocess

    app = Path(__file__).resolve().parent / "app.py"
    cmd = [sys.executable, "-m", "streamlit", "run", str(app), "--server.headless", "true", "--server.port", "8501",
           "--browser.gatherUsageStats", "false", "--server.address", "localhost", "--client.toolbarMode", "minimal",
           "--theme.light.primaryColor", "#2a78d6", "--theme.dark.primaryColor", "#3987e5",
           *(argv if argv is not None else sys.argv[1:])]  # fmt: skip
    print("replay-buffer dashboard: http://localhost:8501  (Ctrl+C to stop)")
    sys.exit(subprocess.call(cmd))


def _setup_logging(level: int) -> None:
    """Per-file progress from the ``replay_buffer`` logger to stderr."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
    logger = logging.getLogger("replay_buffer")
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False


if __name__ == "__main__":
    check_main()
