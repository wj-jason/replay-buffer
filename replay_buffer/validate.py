"""Consistency checks on a parsed session. Any "error" issue means the data or our reading of it is wrong.

Per hand: replayed contributions = each ``bet``; sum(bet) = sum(win) + rake + uncalled;
the big blind (by seat order) posted a big blind.
Across hands: each player's next starting stack = this starting stack + net. A
higher stack is recorded as a "note" (top-up between hands); a lower one is an error.
Per session: hero's sum(bet) = ``<bets>``, sum(win) = ``<wins>``, final stack =
``<chipsout>``, and ``<gamecount>`` = number of games.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise
from typing import Literal

from replay_buffer.derive import PlayerFacts, PositionError, derive
from replay_buffer.model import ActionType, Hand, Session
from replay_buffer.money import fmt
from replay_buffer.replay import Replay, ReplayError, replay

Level = Literal["error", "note"]


@dataclass(frozen=True)
class Issue:
    level: Level
    gamecode: int | None  # None for session-level issues
    message: str

    def __str__(self) -> str:
        where = f"game {self.gamecode}" if self.gamecode is not None else "session"
        return f"[{self.level}] {where}: {self.message}"


@dataclass
class HandResult:
    hand: Hand
    replay: Replay | None
    facts: dict[str, PlayerFacts]
    issues: list[Issue] = field(default_factory=list)


@dataclass
class SessionResult:
    session: Session
    hands: list[HandResult]
    issues: list[Issue]

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.all_issues if i.level == "error"]

    @property
    def all_issues(self) -> list[Issue]:
        return self.issues + [i for h in self.hands for i in h.issues]

    @property
    def ok(self) -> bool:
        return not self.errors


class ValidationError(ValueError):
    def __init__(self, sessioncode: int, errors: list[Issue]) -> None:
        self.errors = errors
        lines = "\n  ".join(str(e) for e in errors)
        super().__init__(f"session {sessioncode}: {len(errors)} failed checks\n  {lines}")


def check_session(session: Session) -> SessionResult:
    hands = [check_hand(h) for h in session.hands]
    issues = _continuity(hands) + _session_totals(session, hands)
    return SessionResult(session=session, hands=hands, issues=issues)


def validate(session: Session) -> SessionResult:
    """Like :func:`check_session`, but raise :class:`ValidationError` on any error."""
    result = check_session(session)
    if not result.ok:
        raise ValidationError(session.sessioncode, result.errors)
    return result


# ------------------------------------------------------------ per hand


def check_hand(hand: Hand) -> HandResult:
    issues: list[Issue] = []

    def err(msg: str) -> None:
        issues.append(Issue("error", hand.gamecode, msg))

    try:
        rp = replay(hand)
    except ReplayError as e:
        err(str(e))
        return HandResult(hand, None, {}, issues)

    for s in hand.seats:
        if rp.contributed[s.name] != s.bet:
            err(f"{s.name}: actions add up to {fmt(rp.contributed[s.name])}, bet is {fmt(s.bet)}")
    bets = sum(s.bet for s in hand.seats)
    wins = sum(s.win for s in hand.seats)
    rake = sum(s.rake for s in hand.seats)
    gap = bets - (wins + rake + rp.uncalled_total)
    # In a split pot each winner's rakeamount is rounded to the cent, so the listed rake can be
    # up to a cent short per extra winner (seen 2026-11-26: $0.53 rake listed as $0.26 + $0.26).
    winners = sum(s.win > 0 for s in hand.seats)
    if gap:
        msg = (
            f"bets {fmt(bets)} != wins {fmt(wins)} + rake {fmt(rake)} "
            f"+ uncalled {fmt(rp.uncalled_total)}"
        )
        if 0 < gap <= winners - 1:
            issues.append(Issue("note", hand.gamecode, f"{msg}: split-pot rake rounding"))
        else:
            err(msg)

    facts: dict[str, PlayerFacts] = {}
    try:
        facts = derive(hand, rp)
    except PositionError as e:
        err(str(e))
    else:
        bb = [n for n, f in facts.items() if f.position == "BB"]
        bb_posters = {s.action.player for s in rp.steps if s.action.type is ActionType.POST_BB}
        if bb and bb[0] not in bb_posters:
            err(f"{bb[0]} is BB by seat order but did not post a big blind")
    return HandResult(hand, rp, facts, issues)


# ------------------------------------------------------------ across hands


def _continuity(hands: list[HandResult]) -> list[Issue]:
    issues: list[Issue] = []
    for prev, nxt in pairwise(hands):
        if prev.replay is None:
            continue
        nxt_stacks = {s.name: s.start_stack for s in nxt.hand.seats}
        for s in prev.hand.seats:
            if s.name not in nxt_stacks:
                continue
            expected = s.start_stack + s.win - s.bet + prev.replay.uncalled[s.name]
            got = nxt_stacks[s.name]
            if got == expected:
                continue
            level: Level = "note" if got > expected else "error"
            what = "topped up" if got > expected else "stack too low"
            issues.append(
                Issue(
                    level,
                    nxt.hand.gamecode,
                    f"{s.name} {what}: starts {fmt(got)}, expected {fmt(expected)} "
                    f"after game {prev.hand.gamecode}",
                )
            )
    return issues


# ------------------------------------------------------------ session totals


def _session_totals(session: Session, hands: list[HandResult]) -> list[Issue]:
    issues: list[Issue] = []

    def err(msg: str) -> None:
        issues.append(Issue("error", None, msg))

    if session.gamecount != len(session.hands):
        err(f"<gamecount> {session.gamecount} but {len(session.hands)} games in the file")
    hero_seats = [
        (h, h.hand.seat_of(session.hero))
        for h in hands
        if any(s.name == session.hero for s in h.hand.seats)
    ]
    if not hero_seats:
        return issues
    bets = sum(s.bet for _, s in hero_seats)
    wins = sum(s.win for _, s in hero_seats)
    if bets != session.bets:
        err(f"hero bets add up to {fmt(bets)}, <bets> is {fmt(session.bets)}")
    if wins != session.wins:
        err(f"hero wins add up to {fmt(wins)}, <wins> is {fmt(session.wins)}")
    last, seat = hero_seats[-1]
    if last.replay is not None:
        final = seat.start_stack + seat.win - seat.bet + last.replay.uncalled[seat.name]
        if final != session.chipsout:
            err(f"hero ends on {fmt(final)}, <chipsout> is {fmt(session.chipsout)}")
    return issues
