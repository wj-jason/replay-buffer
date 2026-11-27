from __future__ import annotations

import shutil
import sqlite3

import pytest

pd = pytest.importorskip("pandas")

from replay_buffer import stats  # noqa: E402
from replay_buffer.config import Sources  # noqa: E402
from replay_buffer.db import connect  # noqa: E402
from replay_buffer.ingest import ingest  # noqa: E402
from tests.conftest import ALPHARD, ELGAFAR  # noqa: E402


@pytest.fixture(scope="module")
def con(tmp_path_factory: pytest.TempPathFactory) -> sqlite3.Connection:
    tmp = tmp_path_factory.mktemp("stats")
    (tmp / "Tables").mkdir()
    for f in (ELGAFAR, ALPHARD):
        shutil.copyfile(f, tmp / "Tables" / f.name)
    sources = Sources({"offpolicy": tmp}, "America/Toronto", {"cash": "Tables"}, tmp / "h.db", None)
    c = connect(sources.db)
    ingest(c, sources, ["cash"])
    return c


def test_summary(con: sqlite3.Connection) -> None:
    s = stats.summary(stats.hero_hands(con))
    assert s["hands"] == 6
    assert s["net"] == pytest.approx(-5.70)
    assert s["bb100"] == pytest.approx(-950.0)  # -57 bb over 6 hands
    assert s["vpip"] == pytest.approx(50.0)
    assert s["pfr"] == pytest.approx(100 / 3)
    assert s["sessions"] == 2


def test_summary_empty(con: sqlite3.Connection) -> None:
    assert stats.summary(stats.hero_hands(con, stats.Filters(stakes=(999,))))["hands"] == 0


def test_by_position_order_and_totals(con: sqlite3.Connection) -> None:
    pos = stats.by_position(stats.hero_hands(con))
    assert list(pos["position"]) == ["CO", "BTN", "SB", "BB"]
    assert pos["hands"].sum() == 6
    assert pos.set_index("position").loc["BTN", "net"] == pytest.approx(-4.74)


def test_cumulative_series_add_up(con: sqlite3.Connection) -> None:
    cum = stats.cumulative(stats.hero_hands(con))
    wide = cum.pivot(index="hand_index", columns="series", values="value")
    assert wide.index[0] == 0 and (wide.iloc[0] == 0).all()
    assert (wide["Showdown"] + wide["Non-showdown"] - wide["Net won"]).abs().max() < 1e-9
    assert wide["Net won"].iloc[-1] == pytest.approx(-5.70)
    in_bb = stats.cumulative(stats.hero_hands(con), unit="bb")
    assert in_bb[in_bb["series"] == "Net won"]["value"].iloc[-1] == pytest.approx(-57.0)


def test_by_session(con: sqlite3.Connection) -> None:
    ses = stats.by_session(stats.hero_hands(con))
    assert dict(zip(ses["sessioncode"], ses["net"], strict=True)) == pytest.approx(
        {282168575: 0.19, 282168598: -5.89}
    )


def test_hand_actions_pot(con: sqlite3.Connection) -> None:
    acts = stats.hand_actions(con, 2522772639)
    assert len(acts) == 15
    assert acts["pot_after"].iloc[-1] == 1018
    players = stats.hand_players(con, 2522772639)
    assert players.loc[players["is_hero"] == 1, "net"].item() == -484


def test_hero_action_letters(con: sqlite3.Connection) -> None:
    df = stats.hero_hands(con).set_index("gamecode")
    assert all(set(v) <= set("FXCBR ") for st in stats.STREETS for v in df[st])
    assert (df["preflop"] != "").all()  # hero acts preflop in every hand dealt
    assert df.loc[2522772639, ["preflop", "flop", "river"]].tolist() == [
        "R C",
        "R C",
        "",
    ]  # all-in on the flop


def test_stat_row_extras(con: sqlite3.Connection) -> None:
    df = stats.hero_hands(con)
    s = stats.stat_row(df)
    for k in ("wtsd", "wsd", "wwsf", "afq"):
        assert 0 <= s[k] <= 100
    sd = df[df["went_to_showdown"] == 1]
    assert s["wsd"] == pytest.approx((sd["win"] > 0).mean() * 100 if len(sd) else 0)


def test_heroes_and_filters(con: sqlite3.Connection) -> None:
    assert stats.heroes(con) == ["offpolicy"]
    assert len(stats.hero_hands(con, stats.Filters(hero="nobody"))) == 0
    assert len(stats.hero_hands(con, stats.Filters(stakes=(10, 2)))) == 6


def test_groupings_add_up(con: sqlite3.Connection) -> None:
    df = stats.hero_hands(con)
    for table in (stats.by_stake(df), stats.by_date(df), stats.by_session(df)):
        assert table["hands"].sum() == 6
        assert table["net"].sum() == pytest.approx(-5.70)


def test_won_counts(con: sqlite3.Connection) -> None:
    df = stats.hero_hands(con)
    s = stats.stat_row(df)
    assert s["hands_won"] == int((df["win"] > 0).sum())
    assert (s["sessions"], s["sessions_won"]) == (2, 1)  # +0.19 and -5.89
    assert s["c100"] == pytest.approx(-5.70 / 6 * 100)


def test_allin_equity_average(con: sqlite3.Connection) -> None:
    s = stats.stat_row(stats.hero_hands(con))
    # one all-in in the fixtures: 8h Jc vs 3c 3h, money in on the 4c 8c 3s flop
    assert s["allin_hands"] == 1
    assert s["allin_eq"] == pytest.approx(5.56, abs=0.1)


def test_sign_segments_split_at_zero() -> None:
    seg = stats.sign_segments(pd.Series([0, 1, 2, 3]), pd.Series([0.0, 2.0, -2.0, -1.0]))
    # 0 -> 2 is up; crosses zero at x = 1.5, shared by both runs; then down
    assert seg.to_dict("list") == {
        "x": [0.0, 1.0, 1.5, 1.5, 2.0, 3.0],
        "y": [0.0, 2.0, 0.0, 0.0, -2.0, -1.0],
        "segment": [0, 0, 0, 1, 1, 1],
        "sign": ["up", "up", "up", "down", "down", "down"],
    }


def test_sign_segments_touching_zero_keeps_the_run() -> None:
    seg = stats.sign_segments(pd.Series([0, 1, 2]), pd.Series([-1.0, 0.0, -1.0]))
    assert set(seg["sign"]) == {"down"} and seg["segment"].nunique() == 1


def test_allin_adjusted_winnings(con: sqlite3.Connection) -> None:
    df = stats.hero_hands(con)
    hand = df[df["allin_equity"].notna()].iloc[0]
    # lost the $9.62 pot (after rake) with ~5.6% equity: adjusted = net + equity * pot
    assert hand["pot_won"] == 962
    assert hand["adj_net"] == pytest.approx(hand["net"] + hand["allin_equity"] * 962)
    other = df[df["allin_equity"].isna()]
    assert (other["adj_net"] == other["net"]).all()
    wide = stats.cumulative(df).pivot(index="hand_index", columns="series", values="value")
    gap = wide["All-in adj."].iloc[-1] - wide["Net won"].iloc[-1]
    assert gap == pytest.approx(hand["allin_equity"] * 9.62)


def test_graph_summary(con: sqlite3.Connection) -> None:
    g = stats.graph_summary(stats.hero_hands(con))
    assert g["hands"] == 6 and g["won"] == pytest.approx(-5.70)
    assert g["days"] >= 1 and g["per_day"] == pytest.approx(g["won"] / g["days"])
    assert g["adj"] > g["won"]
