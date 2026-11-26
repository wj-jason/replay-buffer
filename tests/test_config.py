from __future__ import annotations

from pathlib import Path

import pytest

from replay_buffer import paths
from replay_buffer.config import describe, load_sources

CLIENT = "PokerStars on FanDuel CA"


@pytest.fixture
def appdata(tmp_path: Path) -> Path:
    """A fake %LOCALAPPDATA% with two accounts (one with only tournaments) and a non-account folder."""
    local = tmp_path / "Local"
    data = local / CLIENT / "data"
    (data / "alice" / "History" / "Data" / "Tables").mkdir(parents=True)
    (data / "alice" / "History" / "Data" / "Tables" / "1.xml").write_text("<session/>")
    (data / "bob" / "History" / "Data" / "Tournaments").mkdir(parents=True)
    (data / "logs").mkdir()  # not an account
    return local


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never read the real user config or data dir."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.delenv("REPLAY_BUFFER_CONFIG", raising=False)


def test_finds_every_account(appdata: Path) -> None:
    assert paths.find_accounts(CLIENT, [appdata]) == {
        "alice": appdata / CLIENT / "data" / "alice" / "History" / "Data",
        "bob": appdata / CLIENT / "data" / "bob" / "History" / "Data",
    }


def test_missing_client_folder_finds_nothing(tmp_path: Path) -> None:
    assert paths.find_accounts(CLIENT, [tmp_path / "nowhere"]) == {}


def test_defaults_need_no_user_config(appdata: Path, tmp_path: Path) -> None:
    s = load_sources(appdata_roots=[appdata])
    assert s.user_config is None
    assert set(s.accounts) == {"alice", "bob"}
    assert s.db == tmp_path / "share" / "replay-buffer" / "hands.sqlite"
    assert paths.valid_timezone(s.timezone)
    assert [p.name for p in s.files("cash")] == ["1.xml"]
    assert s.files("tournament") == []  # bob's folder exists but is empty


def test_user_config_overrides(appdata: Path, tmp_path: Path) -> None:
    cfg = tmp_path / "config" / "replay-buffer" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('screen_names = ["bob"]\ntimezone = "Europe/London"\ndb = "~/x.sqlite"\n')
    s = load_sources(appdata_roots=[appdata])
    assert s.user_config == cfg
    assert list(s.accounts) == ["bob"]
    assert s.timezone == "Europe/London"
    assert s.db == Path.home() / "x.sqlite"


def test_explicit_history_roots_skip_detection(tmp_path: Path) -> None:
    root = tmp_path / "data" / "carol" / "History" / "Data"
    cfg = tmp_path / "custom.toml"
    cfg.write_text(f'history_roots = ["{root.as_posix()}"]\n')
    s = load_sources(cfg, appdata_roots=[])
    assert s.accounts == {"carol": root}


def test_config_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "env.toml"
    cfg.write_text('timezone = "Asia/Tokyo"\n')
    monkeypatch.setenv("REPLAY_BUFFER_CONFIG", str(cfg))
    assert load_sources(appdata_roots=[]).timezone == "Asia/Tokyo"


@pytest.mark.parametrize(
    ("text", "error"),
    [('hero = "x"\n', "unknown settings"), ('timezone = "Mars/Olympus"\n', "unknown timezone")],
)
def test_bad_user_config(tmp_path: Path, text: str, error: str) -> None:
    cfg = tmp_path / "bad.toml"
    cfg.write_text(text)
    with pytest.raises(ValueError, match=error):
        load_sources(cfg, appdata_roots=[])


def test_explicit_missing_config_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_sources(tmp_path / "nope.toml", appdata_roots=[])


def test_timezone_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", ":Pacific/Auckland")
    assert paths.local_timezone() == "Pacific/Auckland"
    monkeypatch.setenv("TZ", "Not/AZone")
    assert paths.valid_timezone(paths.local_timezone())  # falls through to the system setting


def test_describe(appdata: Path) -> None:
    text = describe(load_sources(appdata_roots=[appdata]))
    assert "alice:" in text and "cash        Tables (1 files)" in text
    assert "tournament  Tournaments (missing)" in text
