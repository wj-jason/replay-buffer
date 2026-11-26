from replay_buffer.derive import derive, positions
from replay_buffer.model import Session
from replay_buffer.replay import replay
from tests.conftest import hand


def test_positions_five_handed(alphard: Session) -> None:
    # Dealer pokersatan00 (seat 3); seats 1,3,5,6,8.
    assert positions(hand(alphard, 2522772674)) == {
        "pokersatan00": "BTN",
        "HoChiFette": "SB",
        "Highvalue": "BB",
        "DJTDAWG": "HJ",
        "offpolicy": "CO",
    }


def test_positions_wrap_around_seat_ten(alphard: Session) -> None:
    # Dealer samdaman777 in seat 10; SB is seat 3, not seat 11.
    pos = positions(hand(alphard, 2522771495))
    assert pos["samdaman777"] == "BTN"
    assert pos["pokersatan00"] == "SB"
    assert pos["HoChiFette"] == "BB"
    assert pos["DJTDAWG"] == "CO"  # the seat that posted the extra 0.05


def test_positions_heads_up(elgafar: Session) -> None:
    assert positions(elgafar.hands[0]) == {"offpolicy": "BTN", "pokersatan00": "BB"}
    assert positions(elgafar.hands[1]) == {"pokersatan00": "BTN", "offpolicy": "BB"}


def test_hero_net_includes_returned_bet(elgafar: Session) -> None:
    h = elgafar.hands[0]  # hero raises 0.20, wins 0.20, gets 0.10 back
    f = derive(h, replay(h))["offpolicy"]
    assert f.net == 10
    assert f.uncalled == 10


def test_preflop_flags(alphard: Session) -> None:
    h = hand(alphard, 2522772639)
    facts = derive(h, replay(h))
    # DJTDAWG limps, hero raises (open raise, not a 3-bet), pokersatan00 re-raises (3-bet).
    assert facts["DJTDAWG"].vpip and not facts["DJTDAWG"].pfr
    assert facts["offpolicy"].pfr and not facts["offpolicy"].three_bet
    assert facts["pokersatan00"].three_bet
    assert not facts["HoChiFette"].vpip  # BB folded to the 3-bet
    assert not facts["Highvalue"].saw_flop
    assert facts["offpolicy"].went_to_showdown and not facts["offpolicy"].is_allin
    assert facts["DJTDAWG"].is_allin
    assert not facts["pokersatan00"].went_to_showdown  # folded on the flop


def test_blind_post_is_not_vpip(alphard: Session) -> None:
    h = hand(alphard, 2522772322)  # hero SB folds to a raise
    f = derive(h, replay(h))["offpolicy"]
    assert not f.vpip and not f.pfr
    assert f.net == -5
