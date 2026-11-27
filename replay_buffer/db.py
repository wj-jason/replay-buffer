"""SQLite schema and writer. Amounts are integer cents; flags are 0/1.

A session is written in one transaction. Re-writing a session first deletes its old
hands (cascading to players and actions), so re-reading a file that has grown, or one
that was half-written last time, never leaves duplicate or stale rows.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from replay_buffer.validate import SessionResult

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    sessioncode     INTEGER PRIMARY KEY,
    view            TEXT NOT NULL,          -- cash | tournament
    gametype        TEXT NOT NULL,
    tablename       TEXT NOT NULL,
    tablesize       INTEGER NOT NULL,
    mode            TEXT NOT NULL,
    currency        TEXT NOT NULL,
    sb              INTEGER NOT NULL,
    bb              INTEGER NOT NULL,
    startdate       TEXT NOT NULL,          -- local time, ISO 8601 with offset
    start_ts        INTEGER NOT NULL,       -- unix seconds, for sorting across DST
    duration_s      INTEGER NOT NULL,
    gamecount       INTEGER NOT NULL,
    client_version  TEXT NOT NULL,
    hero            TEXT NOT NULL,
    bets            INTEGER NOT NULL,
    wins            INTEGER NOT NULL,
    chipsin         INTEGER NOT NULL,
    chipsout        INTEGER NOT NULL,
    file_path       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS hands (
    gamecode        INTEGER PRIMARY KEY,
    sessioncode     INTEGER NOT NULL REFERENCES sessions ON DELETE CASCADE,
    hand_no         INTEGER NOT NULL,       -- 1-based order within the session
    startdate       TEXT NOT NULL,
    start_ts        INTEGER NOT NULL,
    sb              INTEGER NOT NULL,
    bb              INTEGER NOT NULL,
    dealer_seat     INTEGER NOT NULL,
    num_players     INTEGER NOT NULL,       -- dealt in
    board_flop      TEXT,                   -- "4c 8c 3s"
    board_turn      TEXT,
    board_river     TEXT,
    pot_preflop     INTEGER NOT NULL,       -- chips added on each street (blinds included preflop)
    pot_flop        INTEGER NOT NULL,
    pot_turn        INTEGER NOT NULL,
    pot_river       INTEGER NOT NULL,
    uncalled        INTEGER NOT NULL,       -- returned to the last aggressor
    total_pot       INTEGER NOT NULL,       -- contested pot: sum(bet) - uncalled
    rake            INTEGER NOT NULL,
    showdown        INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS hands_session ON hands (sessioncode, hand_no);

CREATE TABLE IF NOT EXISTS hand_players (
    gamecode        INTEGER NOT NULL REFERENCES hands ON DELETE CASCADE,
    name            TEXT NOT NULL,
    seat            INTEGER NOT NULL,
    position        TEXT,                   -- NULL if not dealt in
    start_stack     INTEGER NOT NULL,
    bet             INTEGER NOT NULL,       -- as in the file: includes the uncalled bet
    win             INTEGER NOT NULL,       -- as in the file: net of rake, excludes uncalled
    rake            INTEGER NOT NULL,
    uncalled        INTEGER NOT NULL,
    net             INTEGER NOT NULL,       -- win - bet + uncalled
    is_allin        INTEGER NOT NULL,
    saw_flop        INTEGER NOT NULL,
    went_to_showdown INTEGER NOT NULL,
    vpip            INTEGER NOT NULL,
    pfr             INTEGER NOT NULL,
    three_bet       INTEGER NOT NULL,
    hole_cards      TEXT,                   -- "8h Jc", NULL if never shown
    is_hero         INTEGER NOT NULL,
    allin_equity    REAL,                   -- 0-1 when the money went in; NULL if not an all-in
    PRIMARY KEY (gamecode, name)
);
CREATE INDEX IF NOT EXISTS hand_players_name ON hand_players (name);

CREATE TABLE IF NOT EXISTS actions (
    gamecode        INTEGER NOT NULL REFERENCES hands ON DELETE CASCADE,
    action_no       INTEGER NOT NULL,
    street          TEXT NOT NULL,          -- blinds | preflop | flop | turn | river
    player          TEXT NOT NULL,
    type_code       INTEGER NOT NULL,
    type_name       TEXT NOT NULL,          -- fold | post_sb | post_bb | call | check | bet | raise
                                            -- (an all-in, type_code 7, is named for what it amounted to)
    amount          INTEGER NOT NULL,       -- chips added by this action
    amount_to       INTEGER NOT NULL,       -- player's street total afterwards
    facing          INTEGER NOT NULL,       -- highest street total before this action
    is_allin        INTEGER NOT NULL,
    PRIMARY KEY (gamecode, action_no)
);

CREATE TABLE IF NOT EXISTS ingested_files (
    path            TEXT PRIMARY KEY,
    view            TEXT NOT NULL,
    mtime_ns        INTEGER NOT NULL,
    size            INTEGER NOT NULL,
    last_ingested   TEXT NOT NULL,          -- UTC ISO 8601
    status          TEXT NOT NULL,          -- ok | error
    message         TEXT,                   -- first error when status = error
    sessioncode     INTEGER
);

CREATE TABLE IF NOT EXISTS ingest_log (
    id              INTEGER PRIMARY KEY,
    run_at          TEXT NOT NULL,          -- UTC ISO 8601
    views           TEXT NOT NULL,
    files_seen      INTEGER NOT NULL,
    files_parsed    INTEGER NOT NULL,
    files_failed    INTEGER NOT NULL,
    hands_new       INTEGER NOT NULL,
    errors          TEXT                    -- one line per failed file
);

CREATE VIEW IF NOT EXISTS hero_hands AS
SELECT h.gamecode, h.sessioncode, s.view, s.tablename, h.startdate, h.start_ts,
       h.sb, h.bb, h.num_players, p.position, p.hole_cards,
       trim(coalesce(h.board_flop, '') || ' ' || coalesce(h.board_turn, '') || ' '
            || coalesce(h.board_river, '')) AS board,
       p.start_stack, p.bet, p.win, p.uncalled, p.net,
       CAST(p.net AS REAL) / h.bb AS net_bb,
       p.vpip, p.pfr, p.three_bet, p.saw_flop, p.went_to_showdown, p.is_allin, p.allin_equity,
       h.total_pot, h.rake
FROM hand_players p
JOIN hands h USING (gamecode)
JOIN sessions s ON s.sessioncode = h.sessioncode
WHERE p.is_hero = 1;

CREATE VIEW IF NOT EXISTS showdowns AS
SELECT h.gamecode, h.startdate, p.name, p.position, p.hole_cards,
       trim(coalesce(h.board_flop, '') || ' ' || coalesce(h.board_turn, '') || ' '
            || coalesce(h.board_river, '')) AS board,
       p.net, p.went_to_showdown
FROM hand_players p
JOIN hands h USING (gamecode)
WHERE p.is_hero = 0 AND p.hole_cards IS NOT NULL;
"""


def connect(path: str | Path) -> sqlite3.Connection:
    """Open (creating if needed) the database and make sure the schema exists."""
    path = Path(path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    # Autocommit mode: transactions are explicit (see :func:`transaction`).
    con = sqlite3.connect(path, timeout=30, isolation_level=None)
    con.execute("PRAGMA foreign_keys = ON")
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version == 1:
        _migrate_1_to_2(con)
    elif version not in (0, SCHEMA_VERSION):
        raise RuntimeError(f"{path}: schema version {version}, this code expects {SCHEMA_VERSION}")
    con.executescript(SCHEMA)
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return con


def _migrate_1_to_2(con: sqlite3.Connection) -> None:
    """Add hand_players.allin_equity; every file is re-read on the next import to fill it."""
    with transaction(con):
        con.execute("ALTER TABLE hand_players ADD COLUMN allin_equity REAL")
        con.execute("DROP VIEW IF EXISTS hero_hands")  # recreated with the new column
        con.execute("UPDATE ingested_files SET mtime_ns = -1")
        con.execute("PRAGMA user_version = 2")


@contextmanager
def transaction(con: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    con.execute("BEGIN")
    try:
        yield con
    except BaseException:
        con.rollback()
        raise
    con.commit()


def hand_count(con: sqlite3.Connection, sessioncode: int) -> int:
    row = con.execute("SELECT count(*) FROM hands WHERE sessioncode = ?", (sessioncode,)).fetchone()
    return int(row[0])


def write_session(con: sqlite3.Connection, result: SessionResult, view: str, path: Path) -> int:
    """Replace everything stored for this session. Call inside :func:`transaction`.

    Returns the number of hands that weren't in the database before.
    """
    s = result.session
    before = hand_count(con, s.sessioncode)
    con.execute("DELETE FROM sessions WHERE sessioncode = ?", (s.sessioncode,))
    con.execute(
        "INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            s.sessioncode, view, s.gametype, s.tablename, s.tablesize, s.mode, s.currency,
            s.sb, s.bb, s.startdate.isoformat(), int(s.startdate.timestamp()),
            int(s.duration.total_seconds()), s.gamecount, s.client_version, s.hero,
            s.bets, s.wins, s.chipsin, s.chipsout, str(path),
        ),
    )  # fmt: skip
    for hand_no, hr in enumerate(result.hands, start=1):
        h, rp = hr.hand, hr.replay
        if rp is None:  # only possible when validation failed; callers don't write those
            raise ValueError(f"game {h.gamecode} has no replay")
        dealer = next(seat.seat for seat in h.seats if seat.dealer)
        con.execute(
            "INSERT INTO hands VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                h.gamecode, s.sessioncode, hand_no, h.startdate.isoformat(),
                int(h.startdate.timestamp()), s.sb, s.bb, dealer, len(h.dealt_in),
                " ".join(h.flop) if h.flop else None, h.turn, h.river,
                *rp.street_pot.values(), rp.uncalled_total, rp.total_pot,
                sum(seat.rake for seat in h.seats), int(rp.showdown),
            ),
        )  # fmt: skip
        for seat in h.seats:
            f = hr.facts.get(seat.name)
            uncalled = rp.uncalled[seat.name]
            con.execute(
                "INSERT INTO hand_players VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    h.gamecode, seat.name, seat.seat, f.position if f else None,
                    seat.start_stack, seat.bet, seat.win, seat.rake, uncalled,
                    seat.win - seat.bet + uncalled,
                    int(seat.name in rp.allin),
                    int(bool(f and f.saw_flop)), int(bool(f and f.went_to_showdown)),
                    int(bool(f and f.vpip)), int(bool(f and f.pfr)),
                    int(bool(f and f.three_bet)),
                    " ".join(seat.hole_cards) if seat.hole_cards else None,
                    int(seat.name == s.hero),
                    f.allin_equity if f else None,
                ),
            )  # fmt: skip
        con.executemany(
            "INSERT INTO actions VALUES (?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    h.gamecode, st.action.no, st.action.street.name.lower(), st.action.player,
                    int(st.action.type), st.kind.name.lower(), st.added, st.amount_to,
                    st.facing, int(st.is_allin),
                )
                for st in rp.steps
            ],
        )  # fmt: skip
    return len(result.hands) - before
