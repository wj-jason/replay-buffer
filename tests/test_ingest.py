from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from replay_buffer.config import Sources
from replay_buffer.db import SCHEMA_VERSION, connect
from replay_buffer.ingest import ingest
from tests.conftest import ALPHARD, ELGAFAR


@pytest.fixture
def sources(tmp_path: Path) -> Sources:
    root = tmp_path / "History" / "Data"
    (root / "Tables").mkdir(parents=True)
    (root / "Tournaments").mkdir()
    return Sources(
        accounts={"offpolicy": root},
        timezone="America/Toronto",
        views={"cash": "Tables", "tournament": "Tournaments"},
        db=tmp_path / "hands.sqlite",
        user_config=None,
    )


@pytest.fixture
def con(sources: Sources) -> sqlite3.Connection:
    return connect(sources.db)


def _place(src: Path, sources: Sources, text: str | None = None) -> Path:
    dest = sources.folders("cash")[0] / src.name
    if text is None:
        shutil.copyfile(src, dest)
    else:
        dest.write_bytes(text.encode())
    return dest


def _bump_mtime(path: Path) -> None:
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


def _counts(con: sqlite3.Connection) -> tuple[int, ...]:
    return tuple(
        con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        for t in ("sessions", "hands", "hand_players", "actions")
    )


def test_load_and_rerun_is_idempotent(con: sqlite3.Connection, sources: Sources) -> None:
    _place(ELGAFAR, sources)
    _place(ALPHARD, sources)
    first = ingest(con, sources, ["cash", "tournament"])
    assert (first.count("ok"), first.hands_new) == (2, 9)
    counts = _counts(con)
    assert counts == (2, 9, 39, 106)

    second = ingest(con, sources, ["cash", "tournament"])
    assert (second.count("unchanged"), second.hands_new) == (2, 0)
    forced = ingest(con, sources, ["cash"], force=True)
    assert (forced.count("ok"), forced.hands_new) == (2, 0)
    assert _counts(con) == counts


def test_growing_file_adds_only_new_hands(con: sqlite3.Connection, sources: Sources) -> None:
    """The client appends hands while the table is open; simulate 3 hands, then all 7."""
    text = ALPHARD.read_bytes().decode()
    cut = text.index(' <game gamecode="2522772032">')
    partial = text[:cut] + "</session>\r\n"
    partial = partial.replace("<gamecount>7</gamecount>", "<gamecount>3</gamecount>")
    partial = partial.replace("<bets>$5.89</bets>", "<bets>$0</bets>")
    path = _place(ALPHARD, sources, partial)
    s1 = ingest(con, sources, ["cash"])
    assert (s1.count("ok"), s1.hands_new) == (1, 3)

    path.write_bytes(text.encode())
    _bump_mtime(path)
    s2 = ingest(con, sources, ["cash"])
    assert (s2.count("ok"), s2.hands_new) == (1, 4)
    assert _counts(con) == (1, 7, 35, 92)
    row = con.execute("SELECT gamecount, bets FROM sessions").fetchone()
    assert row == (7, 589)


def test_half_written_file_fails_then_recovers(con: sqlite3.Connection, sources: Sources) -> None:
    text = ALPHARD.read_bytes().decode()
    path = _place(ALPHARD, sources, text[: len(text) // 2])
    s1 = ingest(con, sources, ["cash"])
    assert s1.count("error") == 1
    assert "bad XML" in (s1.failed[0].message or "")
    assert _counts(con) == (0, 0, 0, 0)
    status = con.execute("SELECT status FROM ingested_files").fetchone()[0]
    assert status == "error"

    assert ingest(con, sources, ["cash"]).count("unchanged") == 1  # not retried until it changes
    path.write_bytes(text.encode())
    _bump_mtime(path)
    s3 = ingest(con, sources, ["cash"])
    assert (s3.count("ok"), s3.hands_new) == (1, 7)


def test_failed_validation_writes_nothing(con: sqlite3.Connection, sources: Sources) -> None:
    bad = ELGAFAR.read_bytes().decode().replace("<wins>$0.39</wins>", "<wins>$0.40</wins>")
    _place(ELGAFAR, sources, bad)
    _place(ALPHARD, sources)
    summary = ingest(con, sources, ["cash"])
    assert summary.count("ok") == 1 and summary.count("error") == 1
    assert "<wins>" in (summary.failed[0].message or "")
    assert con.execute("SELECT sessioncode FROM sessions").fetchall() == [(282168598,)]
    log = con.execute("SELECT files_seen, files_failed, errors FROM ingest_log").fetchone()
    assert log[0:2] == (2, 1) and "282168575.xml" in log[2]


def test_failed_rewrite_keeps_previous_good_data(con: sqlite3.Connection, sources: Sources) -> None:
    path = _place(ALPHARD, sources)
    ingest(con, sources, ["cash"])
    path.write_bytes(ALPHARD.read_bytes()[:500])
    _bump_mtime(path)
    assert ingest(con, sources, ["cash"]).count("error") == 1
    assert _counts(con) == (1, 7, 35, 92)


def test_hero_view_matches_reference_numbers(con: sqlite3.Connection, sources: Sources) -> None:
    _place(ALPHARD, sources)
    ingest(con, sources, ["cash"])
    rows = con.execute(
        "SELECT gamecode, position, hole_cards, net FROM hero_hands ORDER BY start_ts"
    ).fetchall()
    assert sum(r[3] for r in rows) == -589
    assert rows[2] == (2522772639, "BTN", "8h Jc", -484)
    shown = con.execute(
        "SELECT hole_cards FROM showdowns WHERE gamecode = 2522772639 AND name = 'DJTDAWG'"
    ).fetchone()
    assert shown == ("3c 3h",)


def test_stored_amounts_are_consistent(con: sqlite3.Connection, sources: Sources) -> None:
    _place(ELGAFAR, sources)
    _place(ALPHARD, sources)
    ingest(con, sources, ["cash"])
    # Per hand: the actions add up to the bets, and the contested pot = wins + rake.
    bad = con.execute(
        """
        SELECT h.gamecode FROM hands h
        WHERE (SELECT sum(amount) FROM actions a WHERE a.gamecode = h.gamecode)
              != (SELECT sum(bet) FROM hand_players p WHERE p.gamecode = h.gamecode)
           OR h.total_pot != (SELECT sum(win) FROM hand_players p WHERE p.gamecode = h.gamecode) + h.rake
           OR h.pot_preflop + h.pot_flop + h.pot_turn + h.pot_river != h.total_pot + h.uncalled
        """
    ).fetchall()
    assert bad == []


def test_missing_view_folder_is_skipped(con: sqlite3.Connection, sources: Sources) -> None:
    shutil.rmtree(sources.folders("tournament")[0])
    assert ingest(con, sources, ["tournament"]).files == []


def test_schema_version(sources: Sources) -> None:
    con = connect(sources.db)
    assert con.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    con.execute("PRAGMA user_version = 99")
    con.close()
    with pytest.raises(RuntimeError, match="schema version 99"):
        connect(sources.db)


def test_watch_picks_up_new_and_changed_files(sources: Sources, con: sqlite3.Connection) -> None:
    from replay_buffer.ingest import FileResult, watch

    seen: list[FileResult] = []
    polls = iter(range(10))

    def sleep(_: float) -> None:
        # between polls: a new file appears, then nothing changes
        if next(polls) == 0:
            _place(ALPHARD, sources)

    _place(ELGAFAR, sources)
    watch(con, sources, ["cash"], interval=0, report=seen.append, polls=3, sleep=sleep)
    assert [(f.path.name, f.status) for f in seen] == [(ELGAFAR.name, "ok"), (ALPHARD.name, "ok")]
    assert con.execute("SELECT count(*) FROM hands").fetchone()[0] == 9
    # the quiet third poll isn't logged
    assert con.execute("SELECT count(*) FROM ingest_log").fetchone()[0] == 2


def test_migrates_version_1(sources: Sources) -> None:
    """A version-1 database gains allin_equity and re-reads its files on the next import."""
    con = connect(sources.db)
    _place(ALPHARD, sources)
    ingest(con, sources, ["cash"])
    with con:  # roll back to the version-1 shape
        con.execute("DROP VIEW hero_hands")
        con.execute("DROP VIEW showdowns")
        con.execute("ALTER TABLE hand_players DROP COLUMN allin_equity")
        con.execute("PRAGMA user_version = 1")
    con.close()

    con = connect(sources.db)
    assert con.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert con.execute("SELECT count(*) FROM hand_players WHERE allin_equity IS NOT NULL"
                       ).fetchone()[0] == 0  # fmt: skip
    summary = ingest(con, sources, ["cash"])
    assert summary.count("ok") == 1  # re-read although the file didn't change
    eq = con.execute("SELECT allin_equity FROM hero_hands WHERE gamecode = 2522772639").fetchone()[
        0
    ]
    assert eq == pytest.approx(0.056, abs=0.001)  # 8h Jc vs 3c 3h on 4c 8c 3s
