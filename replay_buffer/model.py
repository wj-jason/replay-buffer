"""Plain data for one parsed session file: sessions, hands, seats and actions.

Amounts are integer cents. Cards are two-character strings like ``"As"``, ``"Td"``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum


class Street(IntEnum):
    """iPoker ``<round no=...>``. Blinds and preflop are one betting street."""

    BLINDS = 0
    PREFLOP = 1
    FLOP = 2
    TURN = 3
    RIVER = 4

    @property
    def betting_street(self) -> Street:
        """Blind posts count toward preflop totals."""
        return Street.PREFLOP if self is Street.BLINDS else self


class ActionType(IntEnum):
    """iPoker ``<action type=...>`` codes seen so far (see the vault plan, "Source data")."""

    FOLD = 0
    POST_SB = 1  # usually the small blind; also seen as a live 0.05 post from another seat
    POST_BB = 2
    CALL = 3  # sum = chips added
    CHECK = 4
    BET = 5  # sum = chips added
    ALLIN = 7  # sum = chips added (the whole stack); a bet, raise or call by amount
    RAISE = 23  # sum = street total after the raise (raise-to)

    @property
    def is_post(self) -> bool:
        return self in (ActionType.POST_SB, ActionType.POST_BB)

    @property
    def is_voluntary(self) -> bool:
        """Puts chips in by choice (VPIP-style)."""
        return self in (ActionType.CALL, ActionType.BET, ActionType.RAISE, ActionType.ALLIN)


@dataclass(frozen=True)
class Action:
    no: int
    street: Street
    player: str
    type: ActionType
    sum: int  # raw ``sum`` attribute in cents; meaning depends on ``type``


@dataclass(frozen=True)
class Seat:
    """One player's row in ``<game><general><players>``."""

    name: str
    seat: int
    start_stack: int
    dealer: bool
    bet: int  # total put in this hand, including any uncalled bet that was returned
    win: int  # amount collected, net of rake, excluding a returned uncalled bet
    rake: int
    hole_cards: tuple[str, str] | None  # None when hidden (``X X``) or not dealt


@dataclass(frozen=True)
class Hand:
    gamecode: int
    startdate: datetime
    seats: tuple[Seat, ...]
    actions: tuple[Action, ...]
    flop: tuple[str, str, str] | None
    turn: str | None
    river: str | None
    dealt_in: frozenset[str]  # players with a ``<cards type="Pocket">`` entry

    def seat_of(self, name: str) -> Seat:
        for s in self.seats:
            if s.name == name:
                return s
        raise KeyError(f"game {self.gamecode}: no player {name!r}")

    @property
    def board(self) -> tuple[str, ...]:
        cards: list[str] = list(self.flop or ())
        cards += [c for c in (self.turn, self.river) if c is not None]
        return tuple(cards)


@dataclass(frozen=True)
class Session:
    """One table session file (``<session sessioncode=...>``)."""

    sessioncode: int
    client_version: str
    mode: str  # "real" or play money
    gametype: str  # e.g. "Holdem NL $0.05/$0.10"
    tablename: str
    tablesize: int
    currency: str
    sb: int
    bb: int
    startdate: datetime
    duration: timedelta
    gamecount: int
    hero: str
    bets: int  # hero's total ``bet`` over the session
    wins: int  # hero's total ``win`` over the session
    chipsin: int  # meaning unclear; does not match hero's first stack (see plan)
    chipsout: int  # hero's final stack
    hands: tuple[Hand, ...]
