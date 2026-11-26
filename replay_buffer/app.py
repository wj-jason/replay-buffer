"""Streamlit dashboard: results overview, hand list with a step-by-step replayer, sessions.

Run with ``replay-buffer-gui`` (or ``streamlit run replay_buffer/app.py``). Read-only.
"""

from __future__ import annotations

import html
import sqlite3
import time
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from replay_buffer import stats
from replay_buffer.config import load_sources

# Colours by role (dataviz reference palette); dark values are stepped for the dark surface.
_LIGHT = {
    "s1": "#2a78d6", "s2": "#eb6834", "s3": "#1baf7a", "pos": "#2a78d6", "neg": "#e34948",
    "ink": "#0b0b0b", "ink2": "#52514e", "muted": "#898781", "grid": "#e1e0d9",
    "axis": "#c3c2b7", "card_bg": "#ffffff", "card_border": "rgba(11,11,11,0.15)",
    "red_suit": "#d03b3b", "up": "#006300",
}  # fmt: skip
_DARK = {
    "s1": "#3987e5", "s2": "#d95926", "s3": "#199e70", "pos": "#3987e5", "neg": "#e66767",
    "ink": "#f0efec", "ink2": "#c3c2b7", "muted": "#898781", "grid": "#2c2c2a",
    "axis": "#383835", "card_bg": "#262624", "card_border": "rgba(255,255,255,0.15)",
    "red_suit": "#e66767", "up": "#0ca30c",
}  # fmt: skip
SERIES = ("All hands", "Showdown", "Non-showdown")
SUITS = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}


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


def cumulative_chart(df: pd.DataFrame, c: dict[str, str]) -> alt.LayerChart:
    data = stats.cumulative(df)
    color = alt.Color(
        "series:N",
        scale=alt.Scale(domain=list(SERIES), range=[c["s1"], c["s2"], c["s3"]]),
        legend=alt.Legend(title=None),
    )
    x = alt.X("hand_index:Q", title="Hands played", axis=alt.Axis(tickMinStep=1, grid=False))
    y = alt.Y("dollars:Q", title="Cumulative winnings ($)", axis=alt.Axis(format="$,.2f"))
    base = alt.Chart(data).encode(x=x)
    lines = base.mark_line(strokeWidth=2, interpolate="linear").encode(y=y, color=color)
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=c["axis"]).encode(y="y:Q")

    hover = alt.selection_point(
        fields=["hand_index"], nearest=True, on="pointerover", empty=False, clear="pointerout"
    )
    wide = data.pivot(index="hand_index", columns="series", values="dollars").reset_index()
    tooltip = [alt.Tooltip("hand_index:Q", title="Hand")] + [
        alt.Tooltip(f"{s}:Q", title=s, format="$,.2f") for s in SERIES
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
    chart = alt.LayerChart(layer=[zero, lines, points, rule, labels], height=320)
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


# ------------------------------------------------------------ pages


def overview(df: pd.DataFrame, c: dict[str, str]) -> None:
    s = stats.summary(df)
    cols = st.columns(6)
    cols[0].metric("Hands", f"{s['hands']:,}", help=f"{s['sessions']} sessions")
    cols[1].metric("Net", _money(s["net"]))
    cols[2].metric("bb/100", f"{s['bb100']:,.1f}")
    cols[3].metric("VPIP / PFR", f"{s['vpip']:.0f} / {s['pfr']:.0f}")
    cols[4].metric("3-bet", f"{s['three_bet']:.0f}%")
    cols[5].metric("WTSD", f"{s['wtsd']:.0f}%", help="Went to showdown, of hands that saw a flop")
    if s["hands"] < 1000:
        st.caption(
            f"Only {s['hands']:,} hands: bb/100 and the percentages swing a lot until you have "
            "a few thousand."
        )

    st.subheader("Winnings over time")
    st.altair_chart(cumulative_chart(df, c), width="stretch")

    left, right = st.columns([3, 2])
    pos = stats.by_position(df)
    with left:
        st.subheader("By position")
        st.altair_chart(position_chart(pos, c), width="stretch")
    with right:
        st.subheader("Position detail")
        st.dataframe(
            pos,
            hide_index=True,
            width="stretch",
            column_config={
                "position": "Pos",
                "hands": st.column_config.NumberColumn("Hands", format="%d"),
                "net": st.column_config.NumberColumn("Net", format="dollar"),
                "bb100": st.column_config.NumberColumn("bb/100", format="%.1f"),
                "vpip": st.column_config.NumberColumn("VPIP %", format="%.0f"),
                "pfr": st.column_config.NumberColumn("PFR %", format="%.0f"),
            },
        )
        st.subheader("By stake")
        st.dataframe(
            stats.by_stake(df),
            hide_index=True,
            width="stretch",
            column_config={
                "stake": "Stake",
                "hands": st.column_config.NumberColumn("Hands", format="%d"),
                "net": st.column_config.NumberColumn("Net", format="dollar"),
                "bb100": st.column_config.NumberColumn("bb/100", format="%.1f"),
                "vpip": st.column_config.NumberColumn("VPIP %", format="%.0f"),
                "pfr": st.column_config.NumberColumn("PFR %", format="%.0f"),
            },
        )


def hands_page(con: sqlite3.Connection, df: pd.DataFrame, c: dict[str, str]) -> None:
    f1, f2, f3 = st.columns(3)
    positions = [p for p in stats.POSITION_ORDER if p in set(df["position"])]
    pick_pos = f1.multiselect("Position", positions)
    showdown = f2.selectbox("Showdown", ["Any", "Went to showdown", "No showdown"])
    result = f3.selectbox("Result", ["Any", "Won", "Lost", "Lost 10+ bb", "Won 10+ bb"])
    view = df
    if pick_pos:
        view = view[view["position"].isin(pick_pos)]
    if showdown != "Any":
        view = view[view["went_to_showdown"] == (showdown == "Went to showdown")]
    if result == "Won":
        view = view[view["net"] > 0]
    elif result == "Lost":
        view = view[view["net"] < 0]
    elif result == "Lost 10+ bb":
        view = view[view["net_bb"] <= -10]
    elif result == "Won 10+ bb":
        view = view[view["net_bb"] >= 10]
    view = view.sort_values("start_ts", ascending=False)

    table = pd.DataFrame(
        {
            "Time": view["startdate"].dt.strftime("%b %d %H:%M"),
            "Table": view["tablename"].str.split(",").str[0],
            "Pos": view["position"],
            "Cards": view["hole_cards"].fillna(""),
            "Board": view["board"],
            "Net": view["net"] / 100,
            "bb": view["net_bb"],
            "SD": view["went_to_showdown"].map({1: "✓", 0: ""}),
        }
    )
    st.caption(f"{len(view)} hands · click a row to replay it")
    event = st.dataframe(
        table,
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="single-row",
        column_config={
            "Net": st.column_config.NumberColumn(format="dollar"),
            "bb": st.column_config.NumberColumn(format="%.1f"),
        },
        height=min(38 + 35 * len(table), 420),
    )
    rows = event.selection.rows if event and event.selection else []
    if rows:
        gamecode = int(view.iloc[rows[0]]["gamecode"])
        st.query_params["hand"] = str(gamecode)
    elif "hand" in st.query_params and st.query_params["hand"].isdigit():
        gamecode = int(st.query_params["hand"])  # linkable: /hands?hand=<gamecode>
    elif len(view):
        gamecode = int(view.iloc[0]["gamecode"])
    else:
        return
    replayer(con, gamecode, c)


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


def sessions_page(df: pd.DataFrame) -> None:
    ses = stats.by_session(df)
    ses["started"] = ses["started"].dt.strftime("%Y-%m-%d %H:%M")
    st.dataframe(
        ses.drop(columns=["sessioncode"]),
        hide_index=True,
        width="stretch",
        column_config={
            "started": "Started",
            "table": "Table",
            "stake": "BB",
            "hands": st.column_config.NumberColumn("Hands", format="%d"),
            "net": st.column_config.NumberColumn("Net", format="dollar"),
            "bb100": st.column_config.NumberColumn("bb/100", format="%.1f"),
        },
    )


# ------------------------------------------------------------ main


def main() -> None:
    st.set_page_config(page_title="replay-buffer", page_icon="♠", layout="wide")
    sources = load_sources()
    if not sources.db.exists():
        st.error(f"No database at {sources.db}. Run `replay-buffer-ingest` first.")
        return
    con = _connect(str(sources.db))
    c = _colors()

    st.title("replay-buffer")
    last = con.execute("SELECT run_at FROM ingest_log ORDER BY id DESC LIMIT 1").fetchone()
    if last:
        st.caption(
            f"Last import {pd.Timestamp(last[0]).tz_convert('America/Toronto'):%b %d, %H:%M}"
        )

    f1, f2, f3, _ = st.columns([1, 1, 1, 3])
    view = f1.selectbox("Game", ["All", "Cash", "Tournament"])
    stakes = [r[0] for r in con.execute("SELECT DISTINCT bb FROM hands ORDER BY bb")]
    stake = f2.selectbox(
        "Big blind", ["All", *stakes], format_func=lambda v: v if v == "All" else _cents(v)
    )
    period = f3.selectbox("Period", ["All time", "Last 7 days", "Last 30 days", "Last 90 days"])
    days = {"Last 7 days": 7, "Last 30 days": 30, "Last 90 days": 90}.get(period)
    filters = stats.Filters(
        view=None if view == "All" else view.lower(),
        stake_bb=None if stake == "All" else int(stake),
        since_ts=int(time.time()) - days * 86400 if days else None,
    )
    df = stats.hero_hands(con, filters)
    if df.empty:
        st.info("No hands match these filters.")
        return

    pages = [
        st.Page(lambda: overview(df, c), title="Overview", default=True),
        st.Page(lambda: hands_page(con, df, c), title="Hands", url_path="hands"),
        st.Page(lambda: sessions_page(df), title="Sessions", url_path="sessions"),
    ]
    st.navigation(pages, position="top").run()


main()
