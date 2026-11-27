from __future__ import annotations

import shutil
import sqlite3

import pytest

pd = pytest.importorskip("pandas")

from replay_buffer import replayer, stats  # noqa: E402
from replay_buffer.config import Sources  # noqa: E402
from replay_buffer.db import connect  # noqa: E402
from replay_buffer.ingest import ingest  # noqa: E402
from tests.conftest import ALPHARD, ELGAFAR  # noqa: E402

BIG_LOSS = 2522772639  # hero 8h Jc vs 3c 3h, all-in on the 4c 8c 3s flop


@pytest.fixture(scope="module")
def con(tmp_path_factory: pytest.TempPathFactory) -> sqlite3.Connection:
    tmp = tmp_path_factory.mktemp("replayer")
    (tmp / "Tables").mkdir()
    for f in (ELGAFAR, ALPHARD):
        shutil.copyfile(f, tmp / "Tables" / f.name)
    sources = Sources({"offpolicy": tmp}, "America/Toronto", {"cash": "Tables"}, tmp / "h.db", None)
    c = connect(sources.db)
    ingest(c, sources, ["cash"])
    return c


def _frames(con: sqlite3.Connection, gamecode: int) -> tuple[list, list, list]:
    h = stats.hand_row(con, gamecode)
    players = stats.hand_players(con, gamecode).to_dict("records")
    board = " ".join(x for x in (h["board_flop"], h["board_turn"], h["board_river"]) if x).split()
    acts = stats.hand_actions(con, gamecode).to_dict("records")
    fr, bar = replayer.frames(players, acts, board)
    return fr, bar, players


def test_chips_are_conserved_every_frame(con: sqlite3.Connection) -> None:
    for gamecode in (BIG_LOSS, 2522771232, 2522772674):
        fr, _, players = _frames(con, gamecode)
        start = sum(p["start_stack"] for p in players)
        for f in fr[:-1]:  # before the payout, everything is in stacks, bets or the pot
            assert sum(f.stacks.values()) + sum(f.bets.values()) + f.pot == start


def test_big_loss_walkthrough(con: sqlite3.Connection) -> None:
    fr, bar, players = _frames(con, BIG_LOSS)
    assert fr[0].label == "Blinds posted" and fr[0].board == []
    flop = next(f for f in fr if f.label == "Flop dealt")
    assert flop.board == ["4c", "8c", "3s"] and sum(flop.bets.values()) == 0
    # all-in on the flop, then the turn and river are dealt out before the result
    assert [f.label for f in fr[-3:]] == ["Turn dealt", "River dealt", "Result"]
    assert fr[-1].result["offpolicy"] == -484
    hero = next(p for p in players if p["is_hero"])
    assert fr[-1].stacks["offpolicy"] == hero["start_stack"] - 484
    assert any(a["allin"] for a in bar)
    assert all(fr[a["frame"]].action == k for k, a in enumerate(bar))


def test_render_is_self_contained(con: sqlite3.Connection) -> None:
    fr, bar, players = _frames(con, BIG_LOSS)
    colors = {k: "#000000" for k in ("ink", "ink2", "muted", "up", "down", "card_bg", "card_border",
                                     "s1", "s2", "s3", "neg")}  # fmt: skip
    page = replayer.render(players, fr, bar, 10, colors)
    assert page.startswith("<!doctype html>") and "/*DATA*/" not in page
    assert '"name": "DJTDAWG"' in page and "<script src" not in page
