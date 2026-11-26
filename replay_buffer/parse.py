"""iPoker session XML -> :class:`Session`. Strict: anything unrecognised raises :class:`ParseError`.

Format notes (what each field means, which codes exist) are in the vault plan,
"Source data". The client appends hands to a file while the table is open, so a
file can end mid-way through being written; that shows up as an XML error here.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from replay_buffer.cards import cards
from replay_buffer.model import Action, ActionType, Hand, Seat, Session, Street
from replay_buffer.money import to_cents
from replay_buffer.paths import local_timezone

_DATE_FMT = "%m-%d-%Y %H:%M:%S"

# <session><general> children: the ones we store, plus known ones we skip.
_SESSION_FIELDS = {
    "client_version", "mode", "gametype", "tablename", "tablecurrency", "smallblind",
    "bigblind", "duration", "gamecount", "startdate", "currency", "nickname", "bets",
    "wins", "chipsin", "chipsout", "tablesize",
}  # fmt: skip
_SESSION_SKIPPED = {"statuspoints", "awardpoints", "ipoints"}
_PLAYER_ATTRS = {"name", "seat", "chips", "dealer", "bet", "win", "rakeamount"}
_BOARD = {"Flop": 3, "Turn": 1, "River": 1}


class ParseError(ValueError):
    """The file is not a session we understand."""


def parse_file(path: str | Path, tz: str | None = None) -> Session:
    """``tz``: the timezone the client wrote ``<startdate>`` in (default: this machine's)."""
    path = Path(path)
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        raise ParseError(f"{path.name}: bad XML ({e})") from None
    try:
        return parse_session(root, ZoneInfo(tz or local_timezone()))
    except ParseError as e:
        raise ParseError(f"{path.name}: {e}") from None


def parse_string(xml: str, tz: str | None = None) -> Session:
    return parse_session(ET.fromstring(xml), ZoneInfo(tz or local_timezone()))


# ------------------------------------------------------------ session


def parse_session(root: ET.Element, tz: ZoneInfo) -> Session:
    if root.tag != "session":
        raise ParseError(f"root is <{root.tag}>, expected <session>")
    general = _only(root, "general")
    fields = _general_fields(general)
    games = []
    for child in root:
        if child.tag == "general":
            continue
        if child.tag != "game":
            raise ParseError(f"unknown <session> child <{child.tag}>")
        games.append(child)

    return Session(
        sessioncode=_int(root.get("sessioncode"), "sessioncode"),
        client_version=fields["client_version"],
        mode=fields["mode"],
        gametype=fields["gametype"],
        tablename=fields["tablename"],
        tablesize=_int(fields["tablesize"], "tablesize"),
        currency=fields["currency"],
        sb=_money(fields["smallblind"], "smallblind"),
        bb=_money(fields["bigblind"], "bigblind"),
        startdate=_date(fields["startdate"], tz),
        duration=_duration(fields["duration"]),
        gamecount=_int(fields["gamecount"], "gamecount"),
        hero=fields["nickname"],
        bets=_money(fields["bets"], "bets"),
        wins=_money(fields["wins"], "wins"),
        chipsin=_money(fields["chipsin"], "chipsin"),
        chipsout=_money(fields["chipsout"], "chipsout"),
        hands=tuple(parse_game(g, tz) for g in games),
    )


def _general_fields(general: ET.Element) -> dict[str, str]:
    fields: dict[str, str] = {}
    for child in general:
        if child.tag in _SESSION_SKIPPED:
            continue
        if child.tag not in _SESSION_FIELDS:
            raise ParseError(f"unknown <session><general> field <{child.tag}>")
        fields[child.tag] = (child.text or "").strip()
    missing = _SESSION_FIELDS - fields.keys()
    if missing:
        raise ParseError(f"<session><general> is missing {sorted(missing)}")
    return fields


# ------------------------------------------------------------ game


def parse_game(game: ET.Element, tz: ZoneInfo) -> Hand:
    gamecode = _int(game.get("gamecode"), "gamecode")
    try:
        return _parse_game(game, gamecode, tz)
    except ParseError as e:
        raise ParseError(f"game {gamecode}: {e}") from None


def _parse_game(game: ET.Element, gamecode: int, tz: ZoneInfo) -> Hand:
    general = _only(game, "general")
    startdate: datetime | None = None
    player_elems: list[ET.Element] = []
    for child in general:
        if child.tag == "startdate":
            startdate = _date(child.text or "", tz)
        elif child.tag == "players":
            player_elems = list(child)
        else:
            raise ParseError(f"unknown <game><general> field <{child.tag}>")
    if startdate is None:
        raise ParseError("missing <startdate>")

    pockets: dict[str, tuple[str, str] | None] = {}
    actions: list[Action] = []
    board: dict[str, tuple[str, ...]] = {}
    seen_rounds: set[int] = set()

    for rnd in game:
        if rnd.tag == "general":
            continue
        if rnd.tag != "round":
            raise ParseError(f"unknown <game> child <{rnd.tag}>")
        no = _int(rnd.get("no"), "round no")
        try:
            street = Street(no)
        except ValueError:
            raise ParseError(f"unknown round no={no}") from None
        if no in seen_rounds:
            raise ParseError(f"round {no} appears twice")
        seen_rounds.add(no)
        for el in rnd:
            if el.tag == "action":
                actions.append(_action(el, street))
            elif el.tag == "cards":
                _cards(el, street, pockets, board)
            else:
                raise ParseError(f"unknown <round> child <{el.tag}>")

    seats = tuple(_seat(p, pockets) for p in player_elems)
    names = {s.name for s in seats}
    if len(names) != len(seats):
        raise ParseError("duplicate player name")
    if len({s.seat for s in seats}) != len(seats):
        raise ParseError("two players in one seat")
    for who in [a.player for a in actions] + list(pockets):
        if who not in names:
            raise ParseError(f"{who!r} acts or is dealt cards but is not in <players>")
    actions.sort(key=lambda a: a.no)
    if [a.no for a in actions] != list(range(1, len(actions) + 1)):
        raise ParseError("action numbers are not 1..n")

    flop = board.get("Flop")
    turn = board.get("Turn")
    river = board.get("River")
    if (turn and not flop) or (river and not turn):
        raise ParseError("board cards out of order")
    return Hand(
        gamecode=gamecode,
        startdate=startdate,
        seats=seats,
        actions=tuple(actions),
        flop=(flop[0], flop[1], flop[2]) if flop else None,
        turn=turn[0] if turn else None,
        river=river[0] if river else None,
        dealt_in=frozenset(pockets),
    )


def _action(el: ET.Element, street: Street) -> Action:
    code = _int(el.get("type"), "action type")
    try:
        kind = ActionType(code)
    except ValueError:
        raise ParseError(f"unknown action type={code} (action no={el.get('no')})") from None
    player = el.get("player")
    if not player:
        raise ParseError(f"action no={el.get('no')} has no player")
    return Action(
        no=_int(el.get("no"), "action no"),
        street=street,
        player=player,
        type=kind,
        sum=_money(el.get("sum", ""), "action sum"),
    )


def _cards(
    el: ET.Element,
    street: Street,
    pockets: dict[str, tuple[str, str] | None],
    board: dict[str, tuple[str, ...]],
) -> None:
    kind = el.get("type", "")
    try:
        parsed = cards(el.text or "")
    except ValueError as e:
        raise ParseError(str(e)) from None
    if kind == "Pocket":
        player = el.get("player")
        if not player or street is not Street.PREFLOP:
            raise ParseError("pocket cards need a player and belong to round 1")
        if parsed is not None and len(parsed) != 2:
            raise ParseError(f"{player} has {len(parsed)} hole cards (Hold'em only so far)")
        pockets[player] = (parsed[0], parsed[1]) if parsed else None
    elif kind in _BOARD:
        expected_street = {"Flop": Street.FLOP, "Turn": Street.TURN, "River": Street.RIVER}[kind]
        if street is not expected_street or parsed is None or len(parsed) != _BOARD[kind]:
            raise ParseError(f"bad {kind} cards {el.text!r} in round {int(street)}")
        board[kind] = parsed
    else:
        raise ParseError(f"unknown cards type={kind!r}")


def _seat(p: ET.Element, pockets: dict[str, tuple[str, str] | None]) -> Seat:
    if p.tag != "player":
        raise ParseError(f"unknown <players> child <{p.tag}>")
    unknown = set(p.attrib) - _PLAYER_ATTRS
    if unknown:
        raise ParseError(f"unknown <player> attributes {sorted(unknown)}")
    name = p.get("name") or ""
    if not name:
        raise ParseError("player with no name")
    dealer = p.get("dealer", "0")
    if dealer not in ("0", "1"):
        raise ParseError(f"{name}: dealer={dealer!r}")
    return Seat(
        name=name,
        seat=_int(p.get("seat"), f"{name} seat"),
        start_stack=_money(p.get("chips", ""), f"{name} chips"),
        dealer=dealer == "1",
        bet=_money(p.get("bet", ""), f"{name} bet"),
        win=_money(p.get("win", ""), f"{name} win"),
        rake=_money(p.get("rakeamount", "$0"), f"{name} rakeamount"),
        hole_cards=pockets.get(name),
    )


# ------------------------------------------------------------ helpers


def _only(parent: ET.Element, tag: str) -> ET.Element:
    found = parent.findall(tag)
    if len(found) != 1:
        raise ParseError(f"<{parent.tag}> needs exactly one <{tag}>, found {len(found)}")
    return found[0]


def _int(text: str | None, what: str) -> int:
    try:
        return int(text or "")
    except ValueError:
        raise ParseError(f"{what}: not an integer: {text!r}") from None


def _money(text: str, what: str) -> int:
    try:
        return to_cents(text)
    except ValueError as e:
        raise ParseError(f"{what}: {e}") from None


def _date(text: str, tz: ZoneInfo) -> datetime:
    try:
        return datetime.strptime(text.strip(), _DATE_FMT).replace(tzinfo=tz)
    except ValueError:
        raise ParseError(f"bad date {text!r}") from None


def _duration(text: str) -> timedelta:
    try:
        h, m, s = (int(x) for x in text.split(":"))
    except ValueError:
        raise ParseError(f"bad duration {text!r}") from None
    return timedelta(hours=h, minutes=m, seconds=s)
