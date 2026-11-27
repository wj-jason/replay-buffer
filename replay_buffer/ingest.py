"""Scan the hand-history folders and load new or changed session files into SQLite.

A file is re-read when its mtime or size differs from the last run (the client appends
to a session file while the table is open). Each file is parsed, fully validated and
written in its own transaction; a file that fails to parse or validate is recorded
with status "error" and nothing from it is written. It is retried once it changes
again, or on ``force``. Safe to run as often as you like.

:func:`watch` polls the folders every few seconds for live updates. It polls rather than
using filesystem events because from WSL, changes that Windows programs make under /mnt/c
don't raise inotify events.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from replay_buffer.config import Sources
from replay_buffer.db import transaction, write_session
from replay_buffer.parse import ParseError, parse_file
from replay_buffer.validate import check_session

log = logging.getLogger("replay_buffer")


@dataclass
class FileResult:
    path: Path
    view: str
    status: str  # ok | error | unchanged
    sessioncode: int | None = None
    hands_new: int = 0
    message: str | None = None


@dataclass
class IngestSummary:
    files: list[FileResult] = field(default_factory=list)

    def count(self, status: str) -> int:
        return sum(f.status == status for f in self.files)

    @property
    def hands_new(self) -> int:
        return sum(f.hands_new for f in self.files)

    @property
    def failed(self) -> list[FileResult]:
        return [f for f in self.files if f.status == "error"]


def ingest(
    con: sqlite3.Connection,
    sources: Sources,
    views: list[str],
    force: bool = False,
    log_run: bool = True,
) -> IngestSummary:
    summary = IngestSummary()
    for view in views:
        if not any(f.is_dir() for f in sources.folders(view)):
            log.info("no %s folder for any account, skipping", view)
            continue
        for path in sources.files(view):
            summary.files.append(ingest_file(con, path, view, sources.timezone, force))
    if log_run:
        _log_run(con, views, summary)
    return summary


def watch(
    con: sqlite3.Connection,
    sources: Sources,
    views: list[str],
    interval: float = 5.0,
    report: Callable[[FileResult], None] | None = None,
    polls: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Import changed files every ``interval`` seconds until interrupted.

    Only polls that loaded or failed something go into ``ingest_log``. ``report`` is called
    for each such file. ``polls`` stops after that many polls (for tests).
    """
    done = 0
    while polls is None or done < polls:
        try:
            summary = ingest(con, sources, views, log_run=False)
            changed = [f for f in summary.files if f.status != "unchanged"]
            if changed:
                _log_run(con, views, summary)
                for f in changed:
                    if report:
                        report(f)
        except (OSError, sqlite3.Error) as e:  # e.g. a file vanished mid-poll; try again
            log.error("poll failed: %s", e)
        done += 1
        if polls is None or done < polls:
            sleep(interval)


def ingest_file(
    con: sqlite3.Connection, path: Path, view: str, tz: str, force: bool = False
) -> FileResult:
    # Stat before reading: if the client writes mid-read, the next run sees a newer mtime.
    st = path.stat()
    key = str(path)
    if not force:
        row = con.execute(
            "SELECT mtime_ns, size FROM ingested_files WHERE path = ?", (key,)
        ).fetchone()
        if row == (st.st_mtime_ns, st.st_size):
            return FileResult(path, view, "unchanged")

    result = _load(con, path, view, tz)
    with transaction(con):
        con.execute(
            "INSERT OR REPLACE INTO ingested_files VALUES (?,?,?,?,?,?,?,?)",
            (
                key, view, st.st_mtime_ns, st.st_size, _now(), result.status,
                result.message, result.sessioncode,
            ),
        )  # fmt: skip
    if result.status == "error":
        log.error("%s", result.message)
    else:
        log.info("%s: %d new hands", path.name, result.hands_new)
    return result


def _load(con: sqlite3.Connection, path: Path, view: str, tz: str) -> FileResult:
    try:
        session = parse_file(path, tz=tz)
    except ParseError as e:
        return FileResult(path, view, "error", message=str(e))
    checked = check_session(session)
    if not checked.ok:
        errors = checked.errors
        more = f" (+{len(errors) - 1} more)" if len(errors) > 1 else ""
        msg = f"{path.name}: {errors[0]}{more}"
        return FileResult(path, view, "error", session.sessioncode, message=msg)
    with transaction(con):
        new = write_session(con, checked, view, path)
    return FileResult(path, view, "ok", session.sessioncode, hands_new=new)


def _log_run(con: sqlite3.Connection, views: list[str], summary: IngestSummary) -> None:
    errors = "\n".join(f.message or f.path.name for f in summary.failed) or None
    with transaction(con):
        con.execute(
            "INSERT INTO ingest_log (run_at, views, files_seen, files_parsed, files_failed,"
            " hands_new, errors) VALUES (?,?,?,?,?,?,?)",
            (
                _now(), ",".join(views), len(summary.files), summary.count("ok"),
                summary.count("error"), summary.hands_new, errors,
            ),
        )  # fmt: skip


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
