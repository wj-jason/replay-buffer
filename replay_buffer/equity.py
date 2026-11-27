"""Hold'em hand strength and all-in equity, in pure Python.

Cards are two-character strings ("As", "Td"). :func:`equity` deals out the rest of the board:
every runout when one or two cards are to come (turn and flop all-ins), and a fixed-seed
sample of runouts preflop, where there are ~1.7 million. The same inputs always give the
same answer, and results are cached because the importer re-reads a growing session file.
"""

from __future__ import annotations

import itertools
import random
import zlib
from collections import Counter
from collections.abc import Iterable, Sequence
from functools import lru_cache

RANKS = "23456789TJQKA"
SUITS = "shdc"
DECK = tuple(r + s for r in RANKS for s in SUITS)
PREFLOP_SAMPLES = 20_000  # standard error under 0.4% of equity

Strength = tuple[int, ...]  # (category, tiebreak ranks...); bigger is better


def _straight_high(ranks: set[int]) -> int:
    """Top rank of the best straight in ``ranks`` (0..12), or -1. The wheel's top is 3."""
    for high in range(12, 3, -1):
        if all(high - i in ranks for i in range(5)):
            return high
    if {12, 0, 1, 2, 3} <= ranks:
        return 3
    return -1


def strength(cards: Iterable[str]) -> Strength:
    """Best five-card hand among 5-7 cards, as a comparable tuple.

    Categories: 8 straight flush, 7 quads, 6 full house, 5 flush, 4 straight, 3 trips,
    2 two pair, 1 pair, 0 high card.
    """
    cards = list(cards)
    ranks = [RANKS.index(c[0]) for c in cards]
    suits = [c[1] for c in cards]
    by_suit: dict[str, list[int]] = {}
    for r, s in zip(ranks, suits, strict=True):
        by_suit.setdefault(s, []).append(r)
    flush = next((rs for rs in by_suit.values() if len(rs) >= 5), None)
    if flush is not None:
        sf = _straight_high(set(flush))
        if sf >= 0:
            return (8, sf)
    counts = Counter(ranks)
    # ranks ordered by (count, rank), highest first
    groups = sorted(counts.items(), key=lambda kv: (kv[1], kv[0]), reverse=True)
    if groups[0][1] == 4:
        quad = groups[0][0]
        return (7, quad, max(r for r in ranks if r != quad))
    if groups[0][1] == 3 and len(groups) > 1 and groups[1][1] >= 2:
        return (6, groups[0][0], groups[1][0])
    if flush is not None:
        return (5, *sorted(flush, reverse=True)[:5])
    st = _straight_high(set(ranks))
    if st >= 0:
        return (4, st)
    if groups[0][1] == 3:
        trips = groups[0][0]
        return (3, trips, *sorted((r for r in counts if r != trips), reverse=True)[:2])
    if groups[0][1] == 2 and groups[1][1] == 2:
        hi, lo = groups[0][0], groups[1][0]
        return (2, hi, lo, max(r for r in counts if r not in (hi, lo)))
    if groups[0][1] == 2:
        pair = groups[0][0]
        return (1, pair, *sorted((r for r in counts if r != pair), reverse=True)[:3])
    return (0, *sorted(counts, reverse=True)[:5])


def equity(holes: Sequence[Sequence[str]], board: Sequence[str] = ()) -> tuple[float, ...]:
    """Each player's share of the pot over the possible runouts (ties split), summing to 1."""
    key = tuple(tuple(h) for h in holes)
    return _equity(key, tuple(board))


@lru_cache(maxsize=4096)
def _equity(holes: tuple[tuple[str, ...], ...], board: tuple[str, ...]) -> tuple[float, ...]:
    if len(holes) < 2:
        raise ValueError("equity needs at least two hands")
    used = [c for h in holes for c in h] + list(board)
    if len(set(used)) != len(used):
        raise ValueError(f"duplicate cards: {holes} {board}")
    if len(board) > 5 or any(len(h) != 2 for h in holes):
        raise ValueError(f"bad hands or board: {holes} {board}")
    deck = [c for c in DECK if c not in set(used)]
    need = 5 - len(board)
    if need <= 2:
        runouts: Iterable[tuple[str, ...]] = itertools.combinations(deck, need)
    else:
        rng = random.Random(zlib.crc32(repr((holes, board)).encode()))
        runouts = (tuple(rng.sample(deck, need)) for _ in range(PREFLOP_SAMPLES))

    shares = [0.0] * len(holes)
    n = 0
    for extra in runouts:
        full = board + extra
        scores = [strength(h + full) for h in holes]
        best = max(scores)
        winners = [i for i, sc in enumerate(scores) if sc == best]
        for i in winners:
            shares[i] += 1 / len(winners)
        n += 1
    return tuple(x / n for x in shares)


_NAME = ("Deuce", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Jack", "Queen",
         "King", "Ace")  # fmt: skip
_PLURAL = tuple("Sixes" if n == "Six" else n + "s" for n in _NAME)


def describe(cards: Iterable[str]) -> str:
    """The hand in hand-history words, e.g. "two pair, Eights and Fives"."""
    cat, *r = strength(cards)
    if cat == 8:
        return "a Royal Flush" if r[0] == 12 else f"a straight flush, {_low(r[0])} to {_NAME[r[0]]}"
    if cat == 7:
        return f"four of a kind, {_PLURAL[r[0]]}"
    if cat == 6:
        return f"a full house, {_PLURAL[r[0]]} full of {_PLURAL[r[1]]}"
    if cat == 5:
        return f"a flush, {_NAME[r[0]]} high"
    if cat == 4:
        return f"a straight, {_low(r[0])} to {_NAME[r[0]]}"
    if cat == 3:
        return f"three of a kind, {_PLURAL[r[0]]}"
    if cat == 2:
        return f"two pair, {_PLURAL[r[0]]} and {_PLURAL[r[1]]}"
    if cat == 1:
        return f"a pair of {_PLURAL[r[0]]}"
    return f"high card {_NAME[r[0]]}"


def _low(high: int) -> str:
    return "Ace" if high == 3 else _NAME[high - 4]  # the wheel runs Ace to Five
