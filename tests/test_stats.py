from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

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
    sources = Sources("offpolicy", tmp, "America/Toronto", {"cash": "Tables"}, Path(tmp / "h.db"))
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
    assert stats.summary(stats.hero_hands(con, stats.Filters(stake_bb=999)))["hands"] == 0


def test_by_position_order_and_totals(con: sqlite3.Connection) -> None:
    pos = stats.by_position(stats.hero_hands(con))
    assert list(pos["position"]) == ["CO", "BTN", "SB", "BB"]
    assert pos["hands"].sum() == 6
    assert pos.set_index("position").loc["BTN", "net"] == pytest.approx(-4.74)


def test_cumulative_series_add_up(con: sqlite3.Connection) -> None:
    cum = stats.cumulative(stats.hero_hands(con))
    wide = cum.pivot(index="hand_index", columns="series", values="dollars")
    assert wide.index[0] == 0 and (wide.iloc[0] == 0).all()
    assert (wide["Showdown"] + wide["Non-showdown"] - wide["All hands"]).abs().max() < 1e-9
    assert wide["All hands"].iloc[-1] == pytest.approx(-5.70)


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
