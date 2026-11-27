"""Queries over the database as pandas DataFrames, for the dashboard (needs the ``gui`` extra).

Stat names follow PokerTracker's: VPIP, PFR, 3Bet, WTSD%, W$SD%, W$WSF%, AFq.
bb/100 is computed per hand in that hand's own big blind, so mixed stakes add up fairly.
Percentages are 0-100.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

import pandas as pd

from replay_buffer.paths import local_timezone

POSITION_ORDER = ("UTG", "UTG+1", "UTG+2", "LJ", "HJ", "CO", "BTN", "SB", "BB")
STREETS = ("preflop", "flop", "turn", "river")
LETTERS = {"fold": "F", "check": "X", "call": "C", "bet": "B", "raise": "R"}
SERIES = ("Net won", "All-in adj.", "Showdown", "Non-showdown")


@dataclass(frozen=True)
class Filters:
    view: str | None = None  # cash | tournament | None for all
    stakes: tuple[int, ...] = ()  # big blinds in cents; empty for all
    since_ts: int | None = None  # unix seconds, inclusive
    until_ts: int | None = None  # unix seconds, exclusive
    hero: str | None = None  # screen name; None for every account


def heroes(con: sqlite3.Connection, view: str | None = None) -> list[str]:
    sql = "SELECT DISTINCT hero FROM sessions" + (" WHERE view = ?" if view else "")
    return sorted(r[0] for r in con.execute(sql, (view,) if view else ()))


def hero_hands(
    con: sqlite3.Connection, f: Filters | None = None, tz: str | None = None
) -> pd.DataFrame:
    """One row per hand the hero played, oldest first, with ``hand_index`` 1..n.

    Adds the hero's actions per street as letters (``preflop`` .. ``river``, e.g. "R C") and
    postflop counts for AFq. ``startdate`` is shown in ``tz`` (default: this machine's).
    """
    f = f or Filters()
    where: list[str] = ["1=1"]
    params: list[object] = []
    if f.view:
        where.append("view = ?")
        params.append(f.view)
    if f.stakes:
        where.append(f"bb IN ({','.join('?' * len(f.stakes))})")
        params.extend(f.stakes)
    if f.since_ts:
        where.append("start_ts >= ?")
        params.append(f.since_ts)
    if f.until_ts:
        where.append("start_ts < ?")
        params.append(f.until_ts)
    if f.hero:
        where.append("sessioncode IN (SELECT sessioncode FROM sessions WHERE hero = ?)")
        params.append(f.hero)
    df = pd.read_sql_query(
        "SELECT * FROM (SELECT hh.*, s.duration_s, pw.pot_won FROM hero_hands hh"
        " JOIN sessions s ON s.sessioncode = hh.sessioncode"
        " JOIN (SELECT gamecode, SUM(win) AS pot_won FROM hand_players GROUP BY gamecode) pw"
        " ON pw.gamecode = hh.gamecode)"
        f" WHERE {' AND '.join(where)} ORDER BY start_ts, gamecode",
        con,
        params=params,
    )
    df["hand_index"] = range(1, len(df) + 1)
    # All-in adjusted: in all-in hands, swap what the hero won for their equity share of the
    # pot (after rake). Side pots aren't separated, so a multiway all-in is approximate.
    allin = df["allin_equity"].notna()
    df["adj_net"] = df["net"].astype(float)
    df.loc[allin, "adj_net"] = (df["net"] - df["win"] + df["allin_equity"] * df["pot_won"])[allin]
    df["adj_bb"] = df["adj_net"] / df["bb"]
    df["startdate"] = pd.to_datetime(df["startdate"], utc=True).dt.tz_convert(
        tz or local_timezone()
    )
    counts = ["post_agg", "post_call", "post_fold"]
    df = df.merge(_hero_lines(con), on="gamecode", how="left")
    df[list(STREETS)] = df[list(STREETS)].fillna("")
    df[counts] = df[counts].fillna(0).astype(int)
    return df


def _hero_lines(con: sqlite3.Connection) -> pd.DataFrame:
    """Per hand: the hero's actions on each street as letters, plus postflop action counts."""
    acts = pd.read_sql_query(
        "SELECT a.gamecode, a.street, a.type_name FROM actions a"
        " JOIN hands h USING (gamecode) JOIN sessions s ON s.sessioncode = h.sessioncode"
        " WHERE a.player = s.hero AND a.type_name IN ('fold','check','call','bet','raise')"
        " ORDER BY a.gamecode, a.action_no",
        con,
    )
    cols = ["gamecode", *STREETS, "post_agg", "post_call", "post_fold"]
    if acts.empty:
        return pd.DataFrame(columns=cols)
    acts["street"] = acts["street"].replace("blinds", "preflop")
    acts["letter"] = acts["type_name"].map(LETTERS)
    lines = (
        acts.groupby(["gamecode", "street"])["letter"]
        .agg(" ".join)
        .unstack()
        .reindex(columns=list(STREETS))
    )
    post = acts[acts["street"] != "preflop"]
    counts = pd.DataFrame(
        {
            "post_agg": post["type_name"].isin(["bet", "raise"]).groupby(post["gamecode"]).sum(),
            "post_call": (post["type_name"] == "call").groupby(post["gamecode"]).sum(),
            "post_fold": (post["type_name"] == "fold").groupby(post["gamecode"]).sum(),
        }
    )
    return lines.join(counts).reset_index()[cols]


# ------------------------------------------------------------ stat grids


def stat_row(df: pd.DataFrame) -> dict[str, float]:
    """PokerTracker-style stats over a set of hero hands."""
    n = len(df)
    saw_flop = int(df["saw_flop"].sum()) if n else 0
    showdowns = int(df["went_to_showdown"].sum()) if n else 0
    won = df["win"] > 0 if n else pd.Series(dtype=bool)
    post = int(df["post_agg"].sum() + df["post_call"].sum() + df["post_fold"].sum()) if n else 0
    per_session = df.groupby("sessioncode")["net"].sum() if n else pd.Series(dtype=float)
    return {
        "hands": n,
        "hands_won": int(won.sum()) if n else 0,
        "sessions": len(per_session),
        "sessions_won": int((per_session > 0).sum()),
        "net": df["net"].sum() / 100 if n else 0.0,
        "bb100": df["net_bb"].sum() / n * 100 if n else 0.0,
        "c100": df["net"].sum() / n if n else 0.0,  # dollars per 100 hands
        "vpip": df["vpip"].mean() * 100 if n else 0.0,
        "pfr": df["pfr"].mean() * 100 if n else 0.0,
        "three_bet": df["three_bet"].mean() * 100 if n else 0.0,
        # went to showdown, of hands that saw the flop
        "wtsd": showdowns / saw_flop * 100 if saw_flop else 0.0,
        # won money at showdown, of showdowns
        "wsd": (won & (df["went_to_showdown"] == 1)).sum() / showdowns * 100 if showdowns else 0.0,
        # won money when saw the flop, of hands that saw the flop
        "wwsf": (won & (df["saw_flop"] == 1)).sum() / saw_flop * 100 if saw_flop else 0.0,
        # postflop aggression frequency: bets+raises / (bets+raises+calls+folds)
        "afq": df["post_agg"].sum() / post * 100 if post else 0.0,
        # mean equity when the money went in, over all-in hands (see derive.allin_equity)
        "allin_hands": int(df["allin_equity"].notna().sum()) if n else 0,
        "allin_eq": (
            df["allin_equity"].mean() * 100
            if n and df["allin_equity"].notna().any()
            else float("nan")
        ),
    }


def summary(df: pd.DataFrame) -> dict[str, float]:
    return stat_row(df)


def stat_table(df: pd.DataFrame, key: str) -> pd.DataFrame:
    """One stat row per value of ``key``, in first-seen order."""
    rows = [{key: k, **stat_row(g)} for k, g in df.groupby(key, sort=False)]
    return pd.DataFrame(rows, columns=[key, *stat_row(df.iloc[:0])])


def by_position(df: pd.DataFrame) -> pd.DataFrame:
    out = stat_table(df, "position")
    rank = {p: i for i, p in enumerate(POSITION_ORDER)}
    return out.sort_values("position", key=lambda s: s.map(rank)).reset_index(drop=True)


def by_stake(df: pd.DataFrame) -> pd.DataFrame:
    df = df.assign(stake=df["sb"].map(dollars) + "/" + df["bb"].map(dollars))
    return stat_table(df.sort_values("bb", kind="stable"), "stake")


def by_date(df: pd.DataFrame) -> pd.DataFrame:
    df = df.assign(date=df["startdate"].dt.strftime("%Y-%m-%d"))
    out = stat_table(df, "date")
    return out.sort_values("date").reset_index(drop=True)


def by_session(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("sessioncode", sort=False)
    info = pd.DataFrame(
        {
            "started": g["startdate"].min(),
            "minutes": g["duration_s"].first() / 60,
            "table": g["tablename"].first().str.split(",").str[0],
            "stake": g["sb"].first().map(dollars) + "/" + g["bb"].first().map(dollars),
        }
    ).reset_index()
    out = info.merge(stat_table(df, "sessioncode"), on="sessioncode")
    return out.sort_values("started").reset_index(drop=True)  # oldest first, like PT


def cumulative(df: pd.DataFrame, unit: str = "$") -> pd.DataFrame:
    """Long format for the winnings graph: hand_index, series, value (dollars or big blinds).

    Series: "Net won", "All-in adj." (net won with all-in pots shared by equity), "Showdown",
    "Non-showdown"; the last two add up to "Net won".
    Starts with a zero row at hand 0 so every line begins at 0.
    """
    amount = df["net"] / 100 if unit == "$" else df["net_bb"]
    sd = df["went_to_showdown"] == 1
    wide = pd.DataFrame(
        {
            "hand_index": df["hand_index"],
            "Net won": amount.cumsum(),
            "All-in adj.": (df["adj_net"] / 100 if unit == "$" else df["adj_bb"]).cumsum(),
            "Showdown": amount.where(sd, 0).cumsum(),
            "Non-showdown": amount.where(~sd, 0).cumsum(),
        }
    )
    start = pd.DataFrame({"hand_index": [0]} | {s: [0.0] for s in SERIES})
    wide = pd.concat([start, wide], ignore_index=True)
    return wide.melt("hand_index", var_name="series", value_name="value")


def graph_summary(df: pd.DataFrame) -> dict[str, float]:
    """The figures in the winnings graph's corner box (amounts in dollars)."""
    hands = len(df)
    days = int(df["startdate"].dt.date.nunique()) if hands else 0
    won = float(df["net"].sum()) / 100
    big_blinds = float(df["net_bb"].sum())
    return {
        "hands": hands,
        "won": won,
        "adj": float(df["adj_net"].sum()) / 100 if hands else 0.0,
        "c100": won / hands * 100 if hands else 0.0,
        "bb100": big_blinds / hands * 100 if hands else 0.0,
        "days": days,
        "per_day": won / days if days else 0.0,
    }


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
        "SELECT h.*, s.tablename, s.tablesize FROM hands h JOIN sessions s USING (sessioncode)"
        " WHERE gamecode = ?",
        (gamecode,),
    )
    cols = [c[0] for c in cur.description]
    row = cur.fetchone()
    return dict(zip(cols, row, strict=True)) if row else {}


def dollars(cents: int) -> str:
    return f"${cents / 100:.2f}"


def sign_segments(x: pd.Series, y: pd.Series) -> pd.DataFrame:
    """Split a line into runs above and below zero, for colouring it by sign.

    Returns columns x, y, segment (run number) and sign ("up" or "down"). Where the line
    crosses zero, a point at y = 0 is inserted and shared by both runs, so they join up.
    Points exactly at zero take the sign of the run they're in (the start counts as up).
    """
    xs, ys = list(map(float, x)), list(map(float, y))
    rows: list[tuple[float, float, int, str]] = []
    seg = 0
    sign = "down" if ys and ys[0] < 0 else "up"
    for i, (xi, yi) in enumerate(zip(xs, ys, strict=True)):
        new = "up" if yi > 0 else "down" if yi < 0 else sign
        if i and new != sign:
            x0, y0 = xs[i - 1], ys[i - 1]
            cross = x0 + (xi - x0) * (0 - y0) / (yi - y0) if yi != y0 else xi
            rows.append((cross, 0.0, seg, sign))
            seg += 1
            rows.append((cross, 0.0, seg, new))
            sign = new
        rows.append((xi, yi, seg, sign))
    return pd.DataFrame(rows, columns=["x", "y", "segment", "sign"])
