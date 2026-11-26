from __future__ import annotations

from pathlib import Path

import pytest

from replay_buffer.model import Hand, Session
from replay_buffer.parse import parse_file

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ELGAFAR = FIXTURES / "282168575.xml"  # 2 hands, heads-up, hero in both
ALPHARD = FIXTURES / "282168598.xml"  # 7 hands, hero joins for 4-7
FIXTURE_TZ = "America/Toronto"  # where the fixtures were recorded


@pytest.fixture(scope="session")
def elgafar() -> Session:
    return parse_file(ELGAFAR, tz=FIXTURE_TZ)


@pytest.fixture(scope="session")
def alphard() -> Session:
    return parse_file(ALPHARD, tz=FIXTURE_TZ)


def hand(session: Session, gamecode: int) -> Hand:
    return next(h for h in session.hands if h.gamecode == gamecode)
