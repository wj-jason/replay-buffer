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


def _frames(con: sqlite3.Connection, gamecode: int) -> tuple[list, list, list, list[str]]:
    h = stats.hand_row(con, gamecode)
    players = stats.hand_players(con, gamecode).to_dict("records")
    board = " ".join(x for x in (h["board_flop"], h["board_turn"], h["board_river"]) if x).split()
    acts = stats.hand_actions(con, gamecode).to_dict("records")
    fr, bar, log = replayer.frames(players, acts, board, h | {"gamecode": gamecode})
    return fr, bar, players, log


def test_chips_are_conserved_every_frame(con: sqlite3.Connection) -> None:
    for gamecode in (BIG_LOSS, 2522771232, 2522772674):
        fr, _, players, _ = _frames(con, gamecode)
        start = sum(p["start_stack"] for p in players)
        for f in fr[:-1]:  # before the payout, everything is in stacks, bets or the pot
            assert sum(f.stacks.values()) + sum(f.bets.values()) + f.pot == start


def test_big_loss_walkthrough(con: sqlite3.Connection) -> None:
    fr, bar, players, _ = _frames(con, BIG_LOSS)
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
    fr, bar, players, log = _frames(con, BIG_LOSS)
    colors = {k: "#000000" for k in ("ink", "ink2", "muted", "up", "down", "card_bg", "card_border",
                                     "s1", "s2", "s3", "neg")}  # fmt: skip
    page = replayer.render(players, fr, bar, log, 10, colors)
    assert page.startswith("<!doctype html>") and "/*DATA*/" not in page
    assert '"name": "DJTDAWG"' in page and "<script src" not in page


def test_opponent_cards_can_be_hidden(con: sqlite3.Connection) -> None:
    fr, bar, players, log = _frames(con, BIG_LOSS)
    colors = {k: "#000000" for k in ("ink", "ink2", "muted", "up", "down", "card_bg", "card_border",
                                     "s1", "s2", "s3", "neg")}  # fmt: skip
    shown = replayer.render(players, fr, bar, log, 10, colors)
    hidden = replayer.render(players, fr, bar, log, 10, colors, hero_cards_only=True)
    assert '"heroOnly": false' in shown and '"heroOnly": true' in hidden
    assert 'id="chide"' in shown and "rb-hide-cards" in shown  # the viewer's toggle


def test_history_reads_like_a_hand_history(con: sqlite3.Connection) -> None:
    fr, _, _, log = _frames(con, BIG_LOSS)
    text = "\n".join(log)
    assert log[0].startswith("Hand #2522772639: Hold'em No Limit ($0.05/$0.10) - 2026/09/30")
    assert "Table 'Alphard IV' 6-max" in log[1]
    assert "*** HOLE CARDS ***\nDealt to offpolicy [8h Jc]" in text
    assert "*** FLOP *** [4c 8c 3s]" in text and "*** TURN *** [4c 8c 3s] [5h]" in text
    assert "DJTDAWG: raises" in text and "and is all-in" in text
    assert "offpolicy: shows [8h Jc] (two pair, Eights and Fives)" in text
    assert "DJTDAWG: shows [3c 3h] (a full house, Threes full of Fives)" in text
    assert fr[-1].lines == len(log)


def test_history_never_shows_the_future(con: sqlite3.Connection) -> None:
    """At every frame before the result, the text holds nothing that hadn't happened yet."""
    for gamecode in (BIG_LOSS, 2522771232, 2522772674):
        fr, _, players, log = _frames(con, gamecode)
        hero = next(p for p in players if p["is_hero"])
        opponents_cards = [c for p in players if not p["is_hero"] and isinstance(p["hole_cards"], str)
                           for c in p["hole_cards"].split()]  # fmt: skip
        assert [f.lines for f in fr] == sorted(f.lines for f in fr)  # only ever grows
        for f in fr[:-1]:
            text = "\n".join(log[: f.lines])
            assert "SHOW DOWN" not in text and "collected" not in text and "SUMMARY" not in text
            assert not any(c in text.split("Dealt to")[0] for c in opponents_cards)
            assert not any(f"[{c}" in text or f" {c}]" in text or f" {c} " in text
                           for c in opponents_cards if c not in f.board)  # fmt: skip
            # board cards appear only once dealt
            for c in fr[-1].board:
                if c not in f.board and c not in (hero["hole_cards"] or ""):
                    assert c not in text
