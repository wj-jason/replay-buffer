"""Command line: parse and check hand-history files without touching a database.

replay-buffer-check                       # every file in the cash view
replay-buffer-check --view tournament
replay-buffer-check tests/fixtures/*.xml -v
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from replay_buffer.config import DEFAULT_CONFIG, load_sources
from replay_buffer.money import fmt
from replay_buffer.parse import ParseError, parse_file
from replay_buffer.validate import SessionResult, check_session


def check_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Parse and check hand-history files.")
    parser.add_argument("files", nargs="*", type=Path, help="session XML files (default: a view)")
    parser.add_argument("--view", default="cash", help="which folder to read (cash | tournament)")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("-v", "--verbose", action="store_true", help="print each hero hand")
    args = parser.parse_args(argv)

    sources = load_sources(args.config)
    files = args.files or sources.files(args.view)
    if not files:
        print(f"no files in {sources.folder(args.view)}")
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


if __name__ == "__main__":
    check_main()
