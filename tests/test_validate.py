import pytest

from replay_buffer.config import load_sources
from replay_buffer.model import Session
from replay_buffer.parse import parse_file, parse_string
from replay_buffer.validate import ValidationError, check_session, validate
from tests.conftest import ALPHARD, ELGAFAR


def test_fixtures_pass_every_check(elgafar: Session, alphard: Session) -> None:
    for s in (elgafar, alphard):
        result = validate(s)
        assert result.all_issues == []


def test_alphard_hero_results(alphard: Session) -> None:
    """The plan's reference numbers for session 282168598."""
    result = validate(alphard)
    hero = [
        (h.hand.gamecode, h.facts["offpolicy"].net) for h in result.hands if "offpolicy" in h.facts
    ]
    assert [g for g, _ in hero] == [2522772032, 2522772322, 2522772639, 2522772674]
    assert sum(n for _, n in hero) == -589
    assert dict(hero)[2522772639] == -484


def test_elgafar_hero_net(elgafar: Session) -> None:
    result = validate(elgafar)
    assert sum(h.facts["offpolicy"].net for h in result.hands) == 19  # 7.50 -> 7.69


def _check(path: object, old: str, new: str, count: int = 1) -> list[str]:
    text = path.read_text()  # type: ignore[attr-defined]
    assert old in text, old
    result = check_session(parse_string(text.replace(old, new, count)))
    return [str(i) for i in result.all_issues]


def test_wrong_win_breaks_pot_identity() -> None:
    issues = _check(ALPHARD, 'win="$9.62"', 'win="$9.52"')
    assert any("bets $10.18 != wins $9.52" in i for i in issues)
    # DJTDAWG's next stack is now higher than expected, which on its own looks like a top-up;
    # the pot identity above is what catches it.
    assert any("DJTDAWG topped up" in i for i in issues)


def test_wrong_bet_attribute_is_caught() -> None:
    issues = _check(ALPHARD, 'bet="$0.32" chips="$4.28"', 'bet="$0.30" chips="$4.28"')
    assert any("DJTDAWG: actions add up to $0.32, bet is $0.30" in i for i in issues)


def test_top_up_is_a_note_not_an_error() -> None:
    text = ALPHARD.read_text().replace(
        'chips="$1.80" dealer="0" name="offpolicy"', 'chips="$5.80" dealer="0" name="offpolicy"'
    )
    result = check_session(parse_string(text))
    assert [i.level for i in result.issues] == ["note", "error"]  # top-up, then chipsout mismatch
    assert "topped up" in str(result.issues[0])


def test_session_totals_are_checked() -> None:
    issues = _check(ELGAFAR, "<bets>$0.30</bets>", "<bets>$0.31</bets>")
    assert issues == ["[error] session: hero bets add up to $0.30, <bets> is $0.31"]
    issues = _check(ELGAFAR, "<gamecount>2</gamecount>", "<gamecount>3</gamecount>")
    assert issues == ["[error] session: <gamecount> 3 but 2 games in the file"]


def test_validate_raises() -> None:
    text = ELGAFAR.read_text().replace("<wins>$0.39</wins>", "<wins>$0.40</wins>")
    with pytest.raises(ValidationError, match="1 failed checks"):
        validate(parse_string(text))


@pytest.mark.live
def test_real_history_folder_passes() -> None:
    sources = load_sources()
    files = sources.files("cash")
    if not files:
        pytest.skip("no hand histories on this machine")
    for path in files:
        validate(parse_file(path, tz=sources.timezone))


def test_one_cent_short_with_one_winner_is_still_an_error() -> None:
    # The split-pot allowance is a cent per extra winner; with one winner there is none.
    text = ALPHARD.read_text().replace('win="$9.62"', 'win="$9.61"')
    result = check_session(parse_string(text))
    pot = [i for i in result.all_issues if "bets $10.18" in i.message]
    assert pot and pot[0].level == "error"
