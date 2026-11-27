"""Per-player facts for one hand: position, net result, showdown, preflop stat flags, and
all-in equity."""

from __future__ import annotations

from dataclasses import dataclass

from replay_buffer.equity import equity
from replay_buffer.model import ActionType, Hand, Street
from replay_buffer.replay import Replay

# Seats after the big blind, read from the end: 4-handed has only CO, 6-max adds UTG and HJ.
_EARLY_TO_LATE = ("UTG", "UTG+1", "UTG+2", "LJ", "HJ", "CO")


class PositionError(ValueError):
    pass


@dataclass(frozen=True)
class PlayerFacts:
    name: str
    position: str
    net: int  # win - bet + uncalled
    uncalled: int
    is_allin: bool
    saw_flop: bool
    went_to_showdown: bool
    vpip: bool  # called, bet or raised preflop
    pfr: bool  # raised preflop
    three_bet: bool  # raised preflop facing exactly one raise
    allin_equity: float | None = None  # share of the pot when the money went in; see below


def positions(hand: Hand) -> dict[str, str]:
    """Label each dealt-in player BTN/SB/BB/UTG/.../CO by seat order from the dealer.

    Heads-up the button is also the small blind and is labelled BTN.
    """
    dealt = sorted((s for s in hand.seats if s.name in hand.dealt_in), key=lambda s: s.seat)
    dealers = [s for s in hand.seats if s.dealer]
    if len(dealers) != 1:
        raise PositionError(f"game {hand.gamecode}: {len(dealers)} dealers")
    dealer = dealers[0]
    if dealer.name not in hand.dealt_in:
        raise PositionError(f"game {hand.gamecode}: dealer {dealer.name} was not dealt in")
    n = len(dealt)
    if n < 2:
        raise PositionError(f"game {hand.gamecode}: {n} players dealt in")
    start = next(i for i, s in enumerate(dealt) if s.name == dealer.name)
    order = [dealt[(start + i) % n].name for i in range(n)]  # BTN first, clockwise

    if n == 2:
        return {order[0]: "BTN", order[1]: "BB"}
    rest = n - 3
    if rest > len(_EARLY_TO_LATE):
        raise PositionError(f"game {hand.gamecode}: {n} players is more than 9-handed")
    labels = ["BTN", "SB", "BB", *_EARLY_TO_LATE[len(_EARLY_TO_LATE) - rest :]]
    return dict(zip(order, labels, strict=True))


def allin_equity(hand: Hand, rp: Replay) -> dict[str, float]:
    """Each remaining player's equity at the moment the last chips went in, for all-in hands.

    It applies when the hand reached showdown, at least one remaining player was all-in, at
    most one remaining player still had chips behind (so no more betting was possible),
    the last chips went in before the river, and every remaining player's cards were shown.
    Otherwise the result is empty. Equity is against the other remaining hands over the
    board still to come; side pots aren't separated.
    """
    live = [n for n in hand.dealt_in if n not in rp.folded]
    if len(live) < 2 or not any(n in rp.allin for n in live):
        return {}
    if sum(n not in rp.allin for n in live) > 1:
        return {}  # two players still had chips: not an all-in, just a checked-down hand
    money = [st for st in rp.steps if st.added > 0]
    if not money:
        return {}
    street = money[-1].action.street.betting_street
    if street not in (Street.PREFLOP, Street.FLOP, Street.TURN):
        return {}
    holes = [hand.seat_of(n).hole_cards for n in live]
    if any(h is None for h in holes):
        return {}
    board = {Street.PREFLOP: (), Street.FLOP: hand.flop or (),
             Street.TURN: (*(hand.flop or ()), hand.turn or "")}[street]  # fmt: skip
    if "" in board or (street is not Street.PREFLOP and hand.flop is None):
        return {}
    eq = equity([h for h in holes if h is not None], board)
    return dict(zip(live, eq, strict=True))


def derive(hand: Hand, rp: Replay) -> dict[str, PlayerFacts]:
    pos = positions(hand)
    eq = allin_equity(hand, rp)
    flop_seen = hand.flop is not None
    folded_preflop = {
        s.action.player
        for s in rp.steps
        if s.action.type is ActionType.FOLD and s.action.street.betting_street is Street.PREFLOP
    }
    out: dict[str, PlayerFacts] = {}
    for seat in hand.seats:
        if seat.name not in hand.dealt_in:
            continue
        pre = [
            s
            for s in rp.steps
            if s.action.player == seat.name and s.action.street is Street.PREFLOP
        ]
        uncalled = rp.uncalled[seat.name]
        out[seat.name] = PlayerFacts(
            name=seat.name,
            position=pos[seat.name],
            net=seat.win - seat.bet + uncalled,
            uncalled=uncalled,
            is_allin=seat.name in rp.allin,
            saw_flop=flop_seen and seat.name not in folded_preflop,
            went_to_showdown=rp.showdown and seat.name not in rp.folded,
            vpip=any(s.action.type.is_voluntary for s in pre),
            pfr=any(s.kind is ActionType.RAISE for s in pre),
            three_bet=any(s.kind is ActionType.RAISE and s.raises_before == 1 for s in pre),
            allin_equity=eq.get(seat.name),
        )
    return out
