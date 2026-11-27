"""Walk a hand's actions: chips added per action, street totals, all-ins and uncalled bets.

Semantics (checked on the sample files; see the vault plan):

- posts (type 1/2), calls (3) and bets (5): ``sum`` is the chips added
- raises (23): ``sum`` is the player's street total after the raise
- all-ins (7): ``sum`` is the chips added, which must be the whole stack. The step's
  ``kind`` says what it amounted to: a bet (nothing to call), a raise (more than the bet
  faced) or a call (the bet or less)
- blind posts count toward the preflop street total
- the returned uncalled bet is not in the file. The top contributor gets back
  the excess over the second-highest contributor.

Anything that breaks these rules (a call that doesn't match the bet faced, a check
while facing a bet, putting in more than the stack) raises :class:`ReplayError`, because
it means the semantics above are wrong for that hand.
"""

from __future__ import annotations

from dataclasses import dataclass

from replay_buffer.model import Action, ActionType, Hand, Street


class ReplayError(ValueError):
    """The actions don't add up under the assumed semantics."""


@dataclass(frozen=True)
class Step:
    action: Action
    kind: ActionType  # what the action amounts to: as in the file, except ALLIN is resolved
    added: int  # chips this action put in
    amount_to: int  # player's street total after this action
    facing: int  # highest street total before this action
    raises_before: int  # number of raises (incl. bets) on this street before this action
    is_allin: bool


@dataclass(frozen=True)
class Replay:
    steps: tuple[Step, ...]
    contributed: dict[str, int]  # total put in by each player (matches ``Seat.bet``)
    street_pot: dict[Street, int]  # chips added on each betting street (BLINDS folded into PREFLOP)
    uncalled: dict[str, int]  # returned uncalled bet, 0 for everyone but at most one player
    folded: frozenset[str]
    allin: frozenset[str]

    @property
    def uncalled_total(self) -> int:
        return sum(self.uncalled.values())

    @property
    def total_pot(self) -> int:
        """The pot that was actually contested (after the uncalled bet went back)."""
        return sum(self.contributed.values()) - self.uncalled_total

    @property
    def showdown(self) -> bool:
        """At least two players still in at the end."""
        return len(self.contributed) - len(self.folded) >= 2


def replay(hand: Hand) -> Replay:
    try:
        return _replay(hand)
    except ReplayError as e:
        raise ReplayError(f"game {hand.gamecode}: {e}") from None


def _replay(hand: Hand) -> Replay:
    stack = {s.name: s.start_stack for s in hand.seats}
    contributed = dict.fromkeys(stack, 0)
    street_pot: dict[Street, int] = {st: 0 for st in Street if st is not Street.BLINDS}
    folded: set[str] = set()
    allin: set[str] = set()
    steps: list[Step] = []

    current: Street | None = None
    street_total: dict[str, int] = {}
    raises = 0

    for a in hand.actions:
        street = a.street.betting_street
        if street != current:
            if current is not None and street < current:
                raise ReplayError(f"action {a.no} goes back to {street.name}")
            current, street_total, raises = street, dict.fromkeys(stack, 0), 0
        who = a.player
        if who in folded:
            raise ReplayError(f"action {a.no}: {who} acts after folding")
        if who in allin:
            raise ReplayError(f"action {a.no}: {who} acts after going all-in")
        facing = max(street_total.values())
        mine = street_total[who]

        if a.type is ActionType.RAISE:
            added = a.sum - mine
            if a.sum <= facing:
                raise ReplayError(f"action {a.no}: {who} raises to {a.sum}, not above {facing}")
        elif a.type in (ActionType.FOLD, ActionType.CHECK):
            added = 0
            if a.sum != 0:
                raise ReplayError(f"action {a.no}: {a.type.name} with sum {a.sum}")
            if a.type is ActionType.CHECK and mine != facing:
                raise ReplayError(f"action {a.no}: {who} checks facing {facing - mine}")
        else:
            added = a.sum
        if added < 0:
            raise ReplayError(f"action {a.no}: {who} adds {added}")
        if added > stack[who]:
            raise ReplayError(f"action {a.no}: {who} adds {added} with {stack[who]} behind")

        if a.type is ActionType.ALLIN and added != stack[who]:
            raise ReplayError(f"action {a.no}: {who} all-in for {added} with {stack[who]}")
        stack[who] -= added
        contributed[who] += added
        street_total[who] += added
        street_pot[street] += added
        went_allin = added > 0 and stack[who] == 0
        kind = a.type
        if kind is ActionType.ALLIN:
            if street_total[who] <= facing:
                kind = ActionType.CALL
            else:
                kind = ActionType.BET if facing == 0 else ActionType.RAISE

        if kind is ActionType.CALL and street_total[who] != facing and not went_allin:
            raise ReplayError(
                f"action {a.no}: {who} calls to {street_total[who]}, but the bet is {facing}"
            )
        if a.type is ActionType.BET and facing != 0:
            raise ReplayError(f"action {a.no}: {who} bets facing {facing}")

        steps.append(
            Step(
                action=a,
                kind=kind,
                added=added,
                amount_to=street_total[who],
                facing=facing,
                raises_before=raises,
                is_allin=went_allin,
            )
        )
        if kind in (ActionType.RAISE, ActionType.BET):
            raises += 1
        if a.type is ActionType.FOLD:
            folded.add(who)
        if went_allin:
            allin.add(who)

    return Replay(
        steps=tuple(steps),
        contributed=contributed,
        street_pot=street_pot,
        uncalled=_uncalled(contributed),
        folded=frozenset(folded),
        allin=frozenset(allin),
    )


def _uncalled(contributed: dict[str, int]) -> dict[str, int]:
    out = dict.fromkeys(contributed, 0)
    if len(contributed) < 2:
        return out
    ranked = sorted(contributed.items(), key=lambda kv: kv[1], reverse=True)
    (top, top_amt), (_, second_amt) = ranked[0], ranked[1]
    out[top] = top_amt - second_amt
    return out
