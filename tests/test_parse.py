from datetime import timedelta
from pathlib import Path

import pytest

from replay_buffer.model import ActionType, Session, Street
from replay_buffer.parse import ParseError, parse_file, parse_string
from tests.conftest import ALPHARD, hand


def test_session_fields(alphard: Session) -> None:
    s = alphard
    assert s.sessioncode == 282168598
    assert s.tablename == "Alphard IV, 47271317"
    assert (s.sb, s.bb) == (5, 10)
    assert s.hero == "offpolicy"
    assert (s.bets, s.wins, s.chipsin, s.chipsout) == (589, 0, 669, 180)
    assert s.duration == timedelta(minutes=7, seconds=37)
    assert s.gamecount == len(s.hands) == 7
    assert s.tablesize == 6


def test_dates_are_local_time(alphard: Session) -> None:
    # 22:16:57 local is 02:16:57 UTC next day (EDT, -4h).
    assert alphard.startdate.utcoffset() == timedelta(hours=-4)
    assert alphard.startdate.isoformat() == "2026-09-30T22:16:57-04:00"


def test_hand_contents(alphard: Session) -> None:
    h = hand(alphard, 2522772639)
    assert [s.seat for s in h.seats] == [1, 3, 5, 6, 8]
    hero = h.seat_of("offpolicy")
    assert hero.hole_cards == ("8h", "Jc")
    assert (hero.start_stack, hero.bet, hero.win) == (664, 484, 0)
    assert hero.dealer
    dj = h.seat_of("DJTDAWG")
    assert dj.hole_cards == ("3c", "3h")
    assert dj.rake == 56
    assert h.seat_of("HoChiFette").hole_cards is None
    assert h.board == ("4c", "8c", "3s", "5h", "5s")
    assert len(h.actions) == 15
    assert h.actions[0].street is Street.BLINDS
    assert h.actions[-1].type is ActionType.CALL


def test_hand_without_flop(alphard: Session) -> None:
    h = hand(alphard, 2522772322)
    assert h.flop is None and h.turn is None and h.river is None
    assert h.board == ()


def _mutate(old: str, new: str) -> str:
    text = Path(ALPHARD).read_text()
    assert old in text
    return text.replace(old, new, 1)


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        ('sum="$0.05" type="1"', 'sum="$0.05" type="99"', "unknown action type=99"),
        ('<round no="0">', '<round no="7">', "unknown round no=7"),
        ("<tablesize>6</tablesize>", "<tablesize>6</tablesize><newfield/>", "newfield"),
        ('seat="3" win="$0"/>', 'seat="3" win="$0" sitout="1"/>', "sitout"),
        ("S2 HQ DQ", "S2 HQ", "bad Flop"),
        ('player="Highvalue" sum="$0" type="0"', 'player="Nobody" sum="$0" type="0"', "Nobody"),
    ],
)
def test_unknowns_fail_loudly(old: str, new: str, match: str) -> None:
    with pytest.raises(ParseError, match=match):
        parse_string(_mutate(old, new))


def test_half_written_file_is_a_parse_error(tmp_path: Path) -> None:
    text = Path(ALPHARD).read_text()
    cut = tmp_path / "282168598.xml"
    cut.write_text(text[: len(text) // 2])
    with pytest.raises(ParseError, match="bad XML"):
        parse_file(cut)
