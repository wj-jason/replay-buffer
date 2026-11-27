"""Streamlit dashboard, laid out like PokerTracker's View Stats.

Filters in the sidebar apply to every tab. Tabs: Results (stat grids grouped by stake,
position, session or date; pick a row to see its hands), Graphs (winnings with showdown and
non-showdown lines), Hands (every hand, with a step-by-step replayer).

Run with ``replay-buffer-gui`` (or ``streamlit run replay_buffer/app.py``). It only reads the
database, except for the Import button, which loads new hand histories.
"""

from __future__ import annotations

import datetime as dt
import html
import sqlite3
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import altair as alt
import pandas as pd
import streamlit as st

from replay_buffer import stats
from replay_buffer.config import Sources, load_sources
from replay_buffer.db import connect
from replay_buffer.ingest import ingest

# Colours by role (dataviz reference palette); dark values are stepped for the dark surface.
_LIGHT = {
    "s1": "#2a78d6", "s2": "#eb6834", "s3": "#1baf7a", "pos": "#2a78d6", "neg": "#e34948",
    "ink": "#0b0b0b", "ink2": "#52514e", "muted": "#898781", "grid": "#e1e0d9",
    "axis": "#c3c2b7", "card_bg": "#ffffff", "card_border": "rgba(11,11,11,0.15)",
    "red_suit": "#d03b3b", "up": "#008300", "down": "#d03b3b",
}  # fmt: skip
_DARK = {
    "s1": "#3987e5", "s2": "#d95926", "s3": "#199e70", "pos": "#3987e5", "neg": "#e66767",
    "ink": "#f0efec", "ink2": "#c3c2b7", "muted": "#898781", "grid": "#2c2c2a",
    "axis": "#383835", "card_bg": "#262624", "card_border": "rgba(255,255,255,0.15)",
    "red_suit": "#e66767", "up": "#3fb950", "down": "#f47067",
}  # fmt: skip
SUITS = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}
PERIODS = ("All time", "Today", "Yesterday", "Last 7 days", "Last 30 days", "This month",
           "This year", "Custom range")  # fmt: skip
# Grid columns: stat key -> (header, format, help)
STAT_COLUMNS: dict[str, tuple[str, str, str]] = {
    "hands": ("Hands", "{:,.0f}", "Hands played"),
    "net": ("Won $", "money", "Net won after rake"),
    "bb100": ("bb/100", "{:,.1f}", "Big blinds won per 100 hands"),
    "vpip": ("VPIP", "{:.1f}", "Voluntarily put money in the pot preflop"),
    "pfr": ("PFR", "{:.1f}", "Raised preflop"),
    "three_bet": ("3Bet", "{:.1f}", "Re-raised a preflop raise"),
    "wtsd": ("WTSD%", "{:.1f}", "Went to showdown, of hands that saw the flop"),
    "wsd": ("W$SD%", "{:.1f}", "Won money at showdown, of showdowns"),
    "wwsf": ("W$WSF%", "{:.1f}", "Won money, of hands that saw the flop"),
    "afq": (
        "AFq",
        "{:.1f}",
        "Postflop bets and raises, of all postflop bets, raises, calls, folds",
    ),
}


def _colors() -> dict[str, str]:
    try:
        dark = st.context.theme.type == "dark"
    except AttributeError:
        dark = False
    return _DARK if dark else _LIGHT


@st.cache_resource
def _connect(path: str) -> sqlite3.Connection:
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, check_same_thread=False)


def _money(x: float) -> str:
    return f"-${-x:,.2f}" if x < 0 else f"${x:,.2f}"


def _cents(c: int | float) -> str:
    return _money(c / 100)


# ------------------------------------------------------------ grids


def _signed(c: dict[str, str]) -> Any:
    def color(v: object) -> str:
        if not isinstance(v, int | float) or pd.isna(v) or v == 0:
            return ""
        return f"color: {c['up'] if v > 0 else c['down']}"

    return color


def _grid(
    table: pd.DataFrame,
    c: dict[str, str],
    key: str,
    labels: dict[str, str],
    total: dict[str, Any] | None = None,
    height: int | None = None,
) -> list[int]:
    """A PokerTracker-style grid: green/red money, an optional bold total row.

    ``labels`` names the leading (non-stat) columns. Returns the selected row positions;
    the total row, if picked, comes back as ``len(table)``.
    """  # fmt: skip
    cols = [k for k in labels if k in table] + [k for k in STAT_COLUMNS if k in table]
    view = table[cols].copy()
    if total is not None:
        view = pd.concat([view, pd.DataFrame([total])[cols]], ignore_index=True)
    names = labels | {k: v[0] for k, v in STAT_COLUMNS.items()}
    fmt: dict[str, Any] = {}
    for k in cols:
        f = STAT_COLUMNS[k][1] if k in STAT_COLUMNS else None
        if f == "money":
            fmt[names[k]] = _money
        elif f:
            fmt[names[k]] = f
    view = view.rename(columns=names)
    styler = view.style.format(fmt, na_rep="")
    money_cols = [names[k] for k in ("net", "bb100") if k in cols]
    styler = styler.map(_signed(c), subset=money_cols)
    if total is not None:
        last = len(view) - 1
        styler = styler.apply(
            lambda r: ["font-weight: 700" if r.name == last else "" for _ in r], axis=1
        )
    event = st.dataframe(
        styler,
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="single-row",
        key=key,
        height=height or min(38 + 35 * len(view), 460),
        column_config={
            names[k]: st.column_config.Column(help=STAT_COLUMNS[k][2]) for k in cols
            if k in STAT_COLUMNS
        },
    )  # fmt: skip
    return list(event.selection.rows) if event and event.selection else []


# ------------------------------------------------------------ charts


def _axis_config(chart: alt.LayerChart, c: dict[str, str]) -> alt.LayerChart:
    return (
        chart.configure_axis(
            gridColor=c["grid"], domainColor=c["axis"], tickColor=c["axis"],
            labelColor=c["muted"], titleColor=c["ink2"], labelFontSize=11, titleFontSize=12,
            titleFontWeight="normal",
        )
        .configure_view(strokeWidth=0)
        .configure_legend(labelColor=c["ink2"], titleColor=c["ink2"], orient="top")
    )  # fmt: skip


def winnings_chart(df: pd.DataFrame, c: dict[str, str], unit: str) -> alt.LayerChart:
    """Net won (green), showdown (blue) and non-showdown (red) winnings against hands played."""
    data = stats.cumulative(df, unit)
    fmt = "$,.2f" if unit == "$" else ",.1f"
    color = alt.Color(
        "series:N",
        scale=alt.Scale(domain=list(stats.SERIES), range=[c["s3"], c["s1"], c["s2"]]),
        legend=alt.Legend(title=None),
    )
    x = alt.X("hand_index:Q", title="Hands", axis=alt.Axis(tickMinStep=1, grid=False))
    title = "Winnings ($)" if unit == "$" else "Winnings (big blinds)"
    y = alt.Y("value:Q", title=title, axis=alt.Axis(format=fmt))
    base = alt.Chart(data).encode(x=x)
    lines = base.mark_line(strokeWidth=2, interpolate="linear").encode(y=y, color=color)
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=c["axis"]).encode(y="y:Q")

    hover = alt.selection_point(
        fields=["hand_index"], nearest=True, on="pointerover", empty=False, clear="pointerout"
    )
    wide = data.pivot(index="hand_index", columns="series", values="value").reset_index()
    tooltip = [alt.Tooltip("hand_index:Q", title="Hand")] + [
        alt.Tooltip(f"{s}:Q", title=s, format=fmt) for s in stats.SERIES
    ]
    rule = (
        alt.Chart(wide)
        .mark_rule(color=c["muted"], strokeWidth=1)
        .encode(x="hand_index:Q", opacity=alt.condition(hover, alt.value(1), alt.value(0)),
                tooltip=tooltip)
        .add_params(hover)
    )  # fmt: skip
    points = (
        base.mark_point(filled=True, size=70, stroke=c["card_bg"], strokeWidth=2)
        .encode(y=y, color=color, opacity=alt.condition(hover, alt.value(1), alt.value(0)))
        .transform_filter(hover)
    )
    last = data[data["hand_index"] == data["hand_index"].max()]
    labels = (
        alt.Chart(last)
        .mark_text(align="left", dx=8, fontSize=11, color=c["ink2"])
        .encode(x=x, y=y, text="series:N")
    )
    chart = alt.LayerChart(layer=[zero, lines, points, rule, labels], height=380)
    return _axis_config(chart, c)


def position_chart(pos: pd.DataFrame, c: dict[str, str]) -> alt.LayerChart:
    pos = pos.assign(sign=pos["bb100"].map(lambda v: "Winning" if v >= 0 else "Losing"))
    chart = (
        alt.Chart(pos)
        .mark_bar(cornerRadiusEnd=4, size=28)
        .encode(
            x=alt.X("position:N", sort=list(stats.POSITION_ORDER), title=None,
                    axis=alt.Axis(labelAngle=0, labelColor=c["ink2"], labelFontSize=12)),
            y=alt.Y("bb100:Q", title="bb/100"),
            color=alt.Color("sign:N", scale=alt.Scale(domain=["Winning", "Losing"],
                            range=[c["pos"], c["neg"]]), legend=alt.Legend(title=None)),
            tooltip=[
                alt.Tooltip("position:N", title="Position"),
                alt.Tooltip("hands:Q", title="Hands"),
                alt.Tooltip("net:Q", title="Net", format="$,.2f"),
                alt.Tooltip("bb100:Q", title="bb/100", format=",.1f"),
                alt.Tooltip("vpip:Q", title="VPIP %", format=".0f"),
                alt.Tooltip("pfr:Q", title="PFR %", format=".0f"),
            ],
        )
    )  # fmt: skip
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=c["axis"]).encode(y="y:Q")
    return _axis_config(alt.LayerChart(layer=[chart, zero], height=260), c)


# ------------------------------------------------------------ cards


def _card_html(card: str | None, c: dict[str, str], big: bool = False) -> str:
    size = "1.25rem" if big else "1rem"
    if not card:
        return (
            f'<span style="display:inline-block;min-width:2.1em;padding:.15em .35em;margin:0 .15em;'
            f"border:1px dashed {c['card_border']};border-radius:6px;font-size:{size};"
            f'color:{c["muted"]};text-align:center">?</span>'
        )
    rank, suit = card[0], card[1]
    color = c["red_suit"] if suit in "hd" else c["ink"]
    rank = "10" if rank == "T" else rank
    return (
        f'<span style="display:inline-block;min-width:2.1em;padding:.15em .35em;margin:0 .15em;'
        f"background:{c['card_bg']};border:1px solid {c['card_border']};border-radius:6px;"
        f"font-size:{size};font-weight:600;color:{color};text-align:center;"
        f'font-variant-numeric:tabular-nums">{rank}{SUITS[suit]}</span>'
    )


def _cards_html(cards: str | None, c: dict[str, str], n: int = 2, big: bool = False) -> str:
    if not isinstance(cards, str) or not cards:  # None, or NaN from pandas
        return "".join(_card_html(None, c, big) for _ in range(n))
    return "".join(_card_html(x, c, big) for x in cards.split())


# ------------------------------------------------------------ tabs


def results_tab(con: sqlite3.Connection, df: pd.DataFrame, c: dict[str, str]) -> None:
    s = stats.summary(df)
    st.caption(
        f"{s['hands']:,} hands in {s['sessions']} sessions"
        + (" · small sample: the percentages swing a lot until a few thousand hands"
           if s["hands"] < 1000 else "")
    )  # fmt: skip
    group = st.segmented_control(
        "Group by", ["Stakes", "Position", "Session", "Date"], default="Stakes",
        key="group", label_visibility="collapsed",
    ) or "Stakes"  # fmt: skip
    total = {"stake": "Total", "position": "Total", "date": "Total", "started": "Total"} | s
    if group == "Stakes":
        table, labels = stats.by_stake(df), {"stake": "Stakes"}
        rows = _grid(table, c, "g-stake", labels, total)
        stake = df["sb"].map(stats.dollars) + "/" + df["bb"].map(stats.dollars)
        pick = lambda row: df[stake == row["stake"]]  # noqa: E731
    elif group == "Position":
        table, labels = stats.by_position(df), {"position": "Position"}
        rows = _grid(table, c, "g-pos", labels, total)
        pick = lambda row: df[df["position"] == row["position"]]  # noqa: E731
    elif group == "Session":
        table = stats.by_session(df)
        table["started"] = table["started"].dt.strftime("%Y-%m-%d %H:%M")
        table["minutes"] = table["minutes"].round().astype(int)
        labels = {"started": "Started", "minutes": "Minutes", "table": "Table", "stake": "Stakes"}
        rows = _grid(
            table,
            c,
            "g-ses",
            labels,
            total | {"minutes": table["minutes"].sum(), "table": "", "stake": ""},
        )
        pick = lambda row: df[df["sessioncode"] == row["sessioncode"]]  # noqa: E731
    else:
        table, labels = stats.by_date(df), {"date": "Date"}
        rows = _grid(table, c, "g-date", labels, total)
        day = df["startdate"].dt.strftime("%Y-%m-%d")
        pick = lambda row: df[day == row["date"]]  # noqa: E731

    if not rows:
        st.caption("Pick a row to see its hands.")
        return
    if rows[0] >= len(table):
        subset, name = df, "all"
    else:
        row = table.iloc[rows[0]]
        subset, name = pick(row), f"{group.lower()} {row[next(iter(labels))]}"
    st.subheader(f"Hands · {name}")
    hand_list(con, subset, c, key=f"hl-{group}")


def graphs_tab(df: pd.DataFrame, c: dict[str, str]) -> None:
    unit = st.segmented_control(
        "Units", ["$", "bb"], default="$", key="unit", label_visibility="collapsed",
        format_func=lambda u: "Dollars" if u == "$" else "Big blinds",
    ) or "$"  # fmt: skip
    st.altair_chart(winnings_chart(df, c, unit), width="stretch")
    st.caption(
        "Net won = showdown + non-showdown. Showdown: hands that reached showdown. "
        "Non-showdown: everything else (blinds lost, pots won by betting)."
    )
    st.subheader("bb/100 by position")
    st.altair_chart(position_chart(stats.by_position(df), c), width="stretch")


def hands_tab(con: sqlite3.Connection, df: pd.DataFrame, c: dict[str, str]) -> None:
    hand_list(con, df, c, key="hl-all", link=True)


def hand_list(
    con: sqlite3.Connection,
    hands: pd.DataFrame,
    c: dict[str, str],
    key: str,
    link: bool = False,
) -> None:
    """Hand grid (newest first) with the hero's actions per street; the picked hand replays below."""  # fmt: skip
    # Oldest first, like a session log: new hands arrive at the bottom, so live updates don't
    # shift the rows under a selection.
    view = hands.sort_values(["start_ts", "gamecode"])
    table = pd.DataFrame(
        {
            "Date": view["startdate"].dt.strftime("%Y-%m-%d %H:%M"),
            "Stakes": view["sb"].map(stats.dollars) + "/" + view["bb"].map(stats.dollars),
            "Pos": view["position"],
            "Cards": view["hole_cards"].fillna(""),
            "Board": view["board"],
            "Pre": view["preflop"],
            "Flop": view["flop"],
            "Turn": view["turn"],
            "River": view["river"],
            "Won $": view["net"] / 100,
            "bb": view["net_bb"],
            "SD": view["went_to_showdown"].map({1: "✓", 0: ""}),
        }
    )
    styler = table.style.format({"Won $": _money, "bb": "{:,.1f}"}).map(
        _signed(c), subset=["Won $", "bb"]
    )
    st.caption(
        f"{len(view)} hands, newest at the bottom · F fold, X check, C call, B bet, R raise"
        " · pick one to replay"
    )
    event = st.dataframe(
        styler, hide_index=True, width="stretch", on_select="rerun",
        selection_mode="single-row", key=key, height=min(38 + 35 * len(table), 420),
    )  # fmt: skip
    rows = event.selection.rows if event and event.selection else []
    if rows:
        gamecode = _picked(key, rows, view["gamecode"])
        if link:
            st.query_params["hand"] = str(gamecode)
    elif link and st.query_params.get("hand", "").isdigit():
        gamecode = int(st.query_params["hand"])  # linkable: /hands?hand=<gamecode>
    elif len(view):
        gamecode = int(view.iloc[-1]["gamecode"])  # the latest hand
    else:
        return
    replayer(con, gamecode, c)


def _picked(key: str, rows: list[int], ids: pd.Series) -> int:
    """The picked row's id, kept the same if the rows under the selection change."""
    state = st.session_state.get(f"{key}-picked")
    if state and state[0] == tuple(rows) and state[1] in set(ids):
        return int(state[1])
    ident = int(ids.iloc[rows[0]])
    st.session_state[f"{key}-picked"] = (tuple(rows), ident)
    return ident


def replayer(con: sqlite3.Connection, gamecode: int, c: dict[str, str]) -> None:
    h = stats.hand_row(con, gamecode)
    players = stats.hand_players(con, gamecode)
    actions = stats.hand_actions(con, gamecode)
    st.divider()
    st.subheader(f"Hand {gamecode}")
    st.caption(
        f"{h['tablename'].split(',')[0]} · {_cents(h['sb'])}/{_cents(h['bb'])} · "
        f"{pd.Timestamp(h['startdate']).strftime('%a %b %d %Y, %H:%M:%S')} · "
        f"pot {_cents(h['total_pot'])} · rake {_cents(h['rake'])}"
    )

    max_step = len(actions)
    step = st.slider("Step through the action", 0, max_step, max_step, key=f"step-{gamecode}")
    shown = actions.iloc[:step]
    last_street = shown["street"].iloc[-1] if step else "preflop"
    board = []
    if h["board_flop"] and (last_street in ("flop", "turn", "river") or step == max_step):
        board += h["board_flop"].split()
    if h["board_turn"] and (last_street in ("turn", "river") or step == max_step):
        board.append(h["board_turn"])
    if h["board_river"] and (last_street == "river" or step == max_step):
        board.append(h["board_river"])
    pot = int(shown["amount"].sum()) if step else 0
    st.markdown(
        f'<div style="margin:.25rem 0 1rem 0"><span style="color:{c["ink2"]};margin-right:.5rem">'
        f"Board</span>{''.join(_card_html(x, c, big=True) for x in board) or '-'}"
        f'<span style="color:{c["ink2"]};margin-left:1.5rem">Pot</span> '
        f'<b style="font-size:1.15rem">{_cents(pot)}</b></div>',
        unsafe_allow_html=True,
    )

    left, right = st.columns([2, 3])
    with left:
        rows = []
        for p in players.itertuples():
            put_in = int(shown.loc[shown["player"] == p.name, "amount"].sum()) if step else 0
            folded = bool(((shown["player"] == p.name) & (shown["type_name"] == "fold")).any())
            name = html.escape(p.name) + (" (you)" if p.is_hero else "")
            weight = "700" if p.is_hero else "400"
            opacity = "0.45" if folded else "1"
            net_color = c["up"] if p.net > 0 else (c["neg"] if p.net < 0 else c["muted"])
            net = _cents(p.net) if step == max_step else ""
            rows.append(
                f'<tr style="opacity:{opacity}"><td style="color:{c["muted"]};padding:.25rem .5rem">'
                f'{p.position or ""}</td><td style="font-weight:{weight};padding:.25rem .5rem">'
                f'{name}</td><td style="padding:.25rem .5rem">{_cards_html(p.hole_cards, c)}</td>'
                f'<td style="text-align:right;padding:.25rem .5rem;font-variant-numeric:tabular-nums">'
                f"{_cents(p.start_stack - put_in)}</td>"
                f'<td style="text-align:right;padding:.25rem .5rem;color:{net_color};'
                f'font-variant-numeric:tabular-nums">{net}</td></tr>'
            )
        st.markdown(
            '<table style="width:100%;border-collapse:collapse;font-size:.92rem">'
            f'<tr style="color:{c["muted"]};font-size:.8rem"><th></th><th style="text-align:left">'
            "Player</th><th></th><th style='text-align:right'>Stack</th>"
            "<th style='text-align:right'>Net</th></tr>" + "".join(rows) + "</table>",
            unsafe_allow_html=True,
        )
    with right:
        verbs = {"post_sb": "posts SB", "post_bb": "posts BB", "fold": "folds", "check": "checks",
                 "call": "calls", "bet": "bets", "raise": "raises to"}  # fmt: skip
        hero_name = players.loc[players["is_hero"] == 1, "name"]
        hero_name = hero_name.iloc[0] if len(hero_name) else None
        lines = []
        current = None
        for a in actions.itertuples():
            street = "preflop" if a.street == "blinds" else a.street
            if street != current:
                current = street
                lines.append(
                    f'<div style="margin-top:.5rem;color:{c["muted"]};font-size:.75rem;'
                    f'text-transform:uppercase;letter-spacing:.05em">{street}</div>'
                )
            amount = ""
            if a.type_name == "raise":
                amount = _cents(a.amount_to)
            elif a.amount:
                amount = _cents(a.amount)
            allin = " · all-in" if a.is_allin else ""
            dim = "" if a.action_no <= step else "opacity:.3;"
            hero = "font-weight:700;" if a.player == hero_name else ""
            lines.append(
                f'<div style="{dim}{hero}padding:.1rem 0">{html.escape(a.player)} '
                f"{verbs[a.type_name]} {amount}{allin}</div>"
            )
        uncalled = players[players["uncalled"] > 0]
        for p in uncalled.itertuples():
            lines.append(
                f'<div style="color:{c["ink2"]};padding:.1rem 0;margin-top:.4rem">'
                f"Uncalled {_cents(p.uncalled)} returned to {html.escape(p.name)}</div>"
            )
        st.markdown("".join(lines), unsafe_allow_html=True)


# ------------------------------------------------------------ sidebar


def _period(choice: str, tz: str) -> tuple[int | None, int | None]:
    """Unix-second bounds [since, until) for a period choice, in local time."""
    zone = ZoneInfo(tz)
    today = dt.datetime.now(zone).date()

    def ts(d: dt.date) -> int:
        return int(dt.datetime.combine(d, dt.time(), zone).timestamp())

    day = dt.timedelta(days=1)
    if choice == "Today":
        return ts(today), None
    if choice == "Yesterday":
        return ts(today - day), ts(today)
    if choice == "Last 7 days":
        return ts(today - 6 * day), None
    if choice == "Last 30 days":
        return ts(today - 29 * day), None
    if choice == "This month":
        return ts(today.replace(day=1)), None
    if choice == "This year":
        return ts(today.replace(month=1, day=1)), None
    if choice == "Custom range":
        picked = st.sidebar.date_input("From / to", (today - 29 * day, today), key="range")
        if isinstance(picked, tuple) and len(picked) == 2:
            return ts(picked[0]), ts(picked[1] + day)
    return None, None


def sidebar(con: sqlite3.Connection, sources: Sources) -> pd.DataFrame:
    """Filters (applied to every tab) and the import controls; returns the filtered hands."""
    sb = st.sidebar
    sb.title("replay-buffer")
    game = sb.segmented_control("Game", ["Cash", "Tournament"], default="Cash", key="game")
    view = (game or "Cash").lower()
    players = stats.heroes(con, view) or stats.heroes(con)
    hero = sb.selectbox("Player", players, key="hero") if len(players) > 1 else None
    if len(players) == 1:
        sb.caption(f"Player: **{players[0]}**")

    sb.subheader("Filters")
    stake_rows = con.execute(
        "SELECT DISTINCT h.sb, h.bb FROM hands h JOIN sessions s USING (sessioncode)"
        " WHERE s.view = ? ORDER BY h.bb", (view,),
    ).fetchall()  # fmt: skip
    stake_names = {bb: f"{_cents(sbl)}/{_cents(bb)}" for sbl, bb in stake_rows}
    stakes = sb.multiselect("Stakes", list(stake_names), format_func=lambda bb: stake_names[bb],
                            placeholder="All stakes", key="stakes")  # fmt: skip
    period = sb.selectbox("Date", PERIODS, key="period")
    since, until = _period(period, sources.timezone)
    positions = sb.multiselect("Position", list(stats.POSITION_ORDER), placeholder="All positions",
                               key="positions")  # fmt: skip
    showdown = sb.selectbox("Showdown", ["Any", "Went to showdown", "No showdown"], key="sd")
    result = sb.selectbox("Result", ["Any", "Won", "Lost", "Won 10+ bb", "Lost 10+ bb"],
                          key="result")  # fmt: skip

    sb.divider()
    import_controls(con, sources)

    filters = stats.Filters(view=view, stakes=tuple(stakes), since_ts=since, until_ts=until,
                            hero=hero)  # fmt: skip
    df = stats.hero_hands(con, filters, tz=sources.timezone)
    if positions:
        df = df[df["position"].isin(positions)]
    if showdown != "Any":
        df = df[df["went_to_showdown"] == (showdown == "Went to showdown")]
    keep = {"Won": df["net"] > 0, "Lost": df["net"] < 0, "Won 10+ bb": df["net_bb"] >= 10,
            "Lost 10+ bb": df["net_bb"] <= -10}.get(result)  # fmt: skip
    if keep is not None:
        df = df[keep]
    df = df.reset_index(drop=True)
    df["hand_index"] = range(1, len(df) + 1)
    return df


def _data_version(con: sqlite3.Connection) -> tuple[Any, ...]:
    """Changes whenever an import writes anything."""
    return tuple(con.execute("SELECT max(last_ingested), count(*) FROM ingested_files").fetchone())


def _watch_for_hands(con: sqlite3.Connection, tz: str) -> None:
    """Every few seconds: if an import wrote something, rerun the whole page."""
    if _data_version(con) != st.session_state.get("data_version"):
        st.rerun(scope="app")
    last = con.execute("SELECT max(last_ingested) FROM ingested_files").fetchone()[0]
    when = f"{pd.Timestamp(last).tz_convert(tz):%H:%M:%S}" if last else "never"
    st.caption(f"Live: new hands show up within ~10 s · last import {when}")


_live_check = st.fragment(run_every=5)(_watch_for_hands)


def import_controls(con: sqlite3.Connection, sources: Sources) -> None:
    sb = st.sidebar
    st.session_state["data_version"] = _data_version(con)
    live = sb.toggle(
        "Live updates", value=True, key="live",
        help="Reload when new hands are imported. Turn off to keep the page still.",
    )  # fmt: skip
    if live:
        with sb:
            _live_check(con, sources.timezone)
    else:
        last = con.execute("SELECT max(last_ingested) FROM ingested_files").fetchone()[0]
        when = (
            f"{pd.Timestamp(last).tz_convert(sources.timezone):%b %d, %H:%M}" if last else "never"
        )
        sb.caption(f"Last import: {when}")
    if sb.button("Import now", icon=":material/download:", width="stretch"):
        with sb.status("Importing…") as box:
            writer = connect(sources.db)
            try:
                summary = ingest(writer, sources, list(sources.views))
            finally:
                writer.close()
            box.update(
                label=f"{summary.hands_new} new hands · {summary.count('error')} failed",
                state="error" if summary.count("error") else "complete",
            )
    failed = con.execute(
        "SELECT path, message FROM ingested_files WHERE status = 'error' ORDER BY path"
    ).fetchall()
    if failed:
        with sb.expander(f"{len(failed)} files failed to import", icon=":material/warning:"):
            for path, message in failed:
                st.caption(f"**{Path(path).name}**: {message}")


# ------------------------------------------------------------ main


def main() -> None:
    st.set_page_config(page_title="replay-buffer", page_icon="♠", layout="wide")
    sources = load_sources()
    if not sources.db.exists():
        connect(sources.db).close()  # first run: create an empty database to import into
    con = _connect(str(sources.db))
    c = _colors()
    df = sidebar(con, sources)
    if df.empty:
        st.info("No hands match these filters. New hands appear after the next import.")
        return
    pages = [
        st.Page(lambda: results_tab(con, df, c), title="Results", default=True),
        st.Page(lambda: graphs_tab(df, c), title="Graphs", url_path="graphs"),
        st.Page(lambda: hands_tab(con, df, c), title="Hands", url_path="hands"),
    ]
    st.navigation(pages, position="top").run()


main()
