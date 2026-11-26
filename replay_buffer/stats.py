"""Starter queries over the database, as pandas DataFrames (needs the ``gui`` extra).

bb/100 is computed per hand in that hand's own big blind, so mixed stakes add up fairly.
Percent stats (VPIP, PFR, 3-bet, WTSD) are shares of hero hands, 0-100.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

import pandas as pd

from replay_buffer.paths import local_timezone

POSITION_ORDER = ("UTG", "UTG+1", "UTG+2", "LJ", "HJ", "CO", "BTN", "SB", "BB")


@dataclass(frozen=True)
class Filters:
    view: str | None = None  # cash | tournament | None for all
    stake_bb: int | None = None  # big blind in cents
    since_ts: int | None = None  # unix seconds


def hero_hands(
    con: sqlite3.Connection, f: Filters | None = None, tz: str | None = None
) -> pd.DataFrame:
    """One row per hand the hero played, oldest first, with ``hand_index`` 1..n.

    ``startdate`` is shown in ``tz`` (default: this machine's timezone).
    """
    f = f or Filters()
    where: list[str] = ["1=1"]
    params: list[object] = []
    if f.view:
        where.append("view = ?")
        params.append(f.view)
    if f.stake_bb:
        where.append("bb = ?")
        params.append(f.stake_bb)
    if f.since_ts:
        where.append("start_ts >= ?")
        params.append(f.since_ts)
    df = pd.read_sql_query(
        f"SELECT * FROM hero_hands WHERE {' AND '.join(where)} ORDER BY start_ts, gamecode",
        con,
        params=params,
    )
    df["hand_index"] = range(1, len(df) + 1)
    df["startdate"] = pd.to_datetime(df["startdate"], utc=True).dt.tz_convert(
        tz or local_timezone()
    )
    return df


def summary(df: pd.DataFrame) -> dict[str, float]:
    n = len(df)
    if n == 0:
        return {"hands": 0, "net": 0.0, "bb100": 0.0, "vpip": 0.0, "pfr": 0.0, "three_bet": 0.0,
                "wtsd": 0.0, "sessions": 0}  # fmt: skip
    saw_flop = df["saw_flop"].sum()
    return {
        "hands": n,
        "net": df["net"].sum() / 100,
        "bb100": df["net_bb"].sum() / n * 100,
        "vpip": df["vpip"].mean() * 100,
        "pfr": df["pfr"].mean() * 100,
        "three_bet": df["three_bet"].mean() * 100,
        # went to showdown, as a share of hands that saw the flop
        "wtsd": (df["went_to_showdown"].sum() / saw_flop * 100) if saw_flop else 0.0,
        "sessions": df["sessioncode"].nunique(),
    }


def _group(df: pd.DataFrame, key: str) -> pd.DataFrame:
    g = df.groupby(key, sort=False)
    out = pd.DataFrame(
        {
            "hands": g.size(),
            "net": g["net"].sum() / 100,
            "bb100": g["net_bb"].sum() / g.size() * 100,
            "vpip": g["vpip"].mean() * 100,
            "pfr": g["pfr"].mean() * 100,
        }
    )
    return out.reset_index()


def by_position(df: pd.DataFrame) -> pd.DataFrame:
    out = _group(df, "position")
    rank = {p: i for i, p in enumerate(POSITION_ORDER)}
    return out.sort_values("position", key=lambda s: s.map(rank)).reset_index(drop=True)


def by_stake(df: pd.DataFrame) -> pd.DataFrame:
    df = df.assign(stake=df["sb"].map(_dollars) + "/" + df["bb"].map(_dollars))
    return _group(df, "stake")


def by_session(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("sessioncode", sort=False)
    out = pd.DataFrame(
        {
            "started": g["startdate"].min(),
            "table": g["tablename"].first(),
            "stake": g["bb"].first().map(_dollars),
            "hands": g.size(),
            "net": g["net"].sum() / 100,
            "bb100": g["net_bb"].sum() / g.size() * 100,
        }
    )
    return out.reset_index().sort_values("started", ascending=False).reset_index(drop=True)


def cumulative(df: pd.DataFrame) -> pd.DataFrame:
    """Long format for a line chart: hand_index, series, dollars.

    Series: "All hands", "Showdown", "Non-showdown". The last two add up to the first.
    Starts with a zero row at hand 0 so every line begins at $0.
    """
    sd = df["went_to_showdown"] == 1
    wide = pd.DataFrame(
        {
            "hand_index": df["hand_index"],
            "All hands": df["net"].cumsum() / 100,
            "Showdown": df["net"].where(sd, 0).cumsum() / 100,
            "Non-showdown": df["net"].where(~sd, 0).cumsum() / 100,
        }
    )
    start = pd.DataFrame({"hand_index": [0], "All hands": [0.0], "Showdown": [0.0],
                          "Non-showdown": [0.0]})  # fmt: skip
    wide = pd.concat([start, wide], ignore_index=True)
    return wide.melt("hand_index", var_name="series", value_name="dollars")


# ------------------------------------------------------------ one hand


def hand_players(con: sqlite3.Connection, gamecode: int) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT seat, name, position, start_stack, hole_cards, bet, win, uncalled, net, is_hero,"
        " went_to_showdown FROM hand_players WHERE gamecode = ? ORDER BY seat",
        con,
        params=[gamecode],
    )


def hand_actions(con: sqlite3.Connection, gamecode: int) -> pd.DataFrame:
    """Actions with the pot size after each one."""
    df = pd.read_sql_query(
        "SELECT action_no, street, player, type_name, amount, amount_to, facing, is_allin"
        " FROM actions WHERE gamecode = ? ORDER BY action_no",
        con,
        params=[gamecode],
    )
    df["pot_after"] = df["amount"].cumsum()
    return df


def hand_row(con: sqlite3.Connection, gamecode: int) -> dict[str, Any]:
    cur = con.execute(
        "SELECT h.*, s.tablename FROM hands h JOIN sessions s USING (sessioncode)"
        " WHERE gamecode = ?",
        (gamecode,),
    )
    cols = [c[0] for c in cur.description]
    row = cur.fetchone()
    return dict(zip(cols, row, strict=True)) if row else {}


def _dollars(cents: int) -> str:
    return f"${cents / 100:.2f}"
