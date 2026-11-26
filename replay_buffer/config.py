"""Settings: shipped defaults (``configs/sources.toml``), an optional user config, then detection.

Nothing personal is hard-coded: accounts, timezone and database location are found at
run time (see :mod:`replay_buffer.paths`) unless the user config sets them.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from replay_buffer import paths

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO_ROOT / "configs" / "sources.toml"
USER_CONFIG_ENV = "REPLAY_BUFFER_CONFIG"
_USER_KEYS = {"screen_names", "history_roots", "timezone", "db", "client_dir", "views"}


@dataclass(frozen=True)
class Sources:
    accounts: dict[str, Path]  # screen name -> the account's History/Data folder
    timezone: str
    views: dict[str, str]  # view name -> subfolder of each History/Data folder
    db: Path
    user_config: Path | None  # the user config that was read, if any

    def folders(self, view: str) -> list[Path]:
        if view not in self.views:
            raise ValueError(f"unknown view {view!r}; choose from {sorted(self.views)}")
        return [root / self.views[view] for root in self.accounts.values()]

    def files(self, view: str) -> list[Path]:
        """Session files for a view across all accounts, oldest session first."""
        found = [
            p for folder in self.folders(view) if folder.is_dir() for p in folder.glob("*.xml")
        ]
        return sorted(found, key=lambda p: (len(p.stem), p.stem))


def user_config_path() -> Path:
    env = os.environ.get(USER_CONFIG_ENV)
    return Path(env) if env else paths.config_dir() / "config.toml"


def load_sources(
    user_config: str | Path | None = None,
    defaults: str | Path = DEFAULT_CONFIG,
    appdata_roots: list[Path] | None = None,
) -> Sources:
    """Build settings. ``appdata_roots`` replaces %LOCALAPPDATA% detection (for tests)."""
    settings: dict[str, Any] = _read(Path(defaults)) if Path(defaults).is_file() else {}
    user_path = Path(user_config) if user_config else user_config_path()
    used: Path | None = None
    if user_path.is_file():
        user = _read(user_path)
        unknown = set(user) - _USER_KEYS
        if unknown:
            raise ValueError(f"{user_path}: unknown settings {sorted(unknown)}")
        settings |= user
        used = user_path
    elif user_config:
        raise FileNotFoundError(f"config not found: {user_path}")

    client_dir = settings.get("client_dir", "PokerStars on FanDuel CA")
    views = {name: v["subdir"] for name, v in settings.get("views", {}).items()}
    if not views:
        raise ValueError("no views configured (expected [views.<name>] subdir = ...)")

    if "history_roots" in settings:
        # .../data/<screen name>/History/Data -> key by screen name
        accounts = {
            Path(r).parent.parent.name or str(r): Path(r) for r in settings["history_roots"]
        }
    else:
        accounts = paths.find_accounts(client_dir, appdata_roots)
    if "screen_names" in settings:
        wanted = set(settings["screen_names"])
        accounts = {k: v for k, v in accounts.items() if k in wanted}

    timezone = settings.get("timezone") or paths.local_timezone()
    if not paths.valid_timezone(timezone):
        raise ValueError(f"unknown timezone {timezone!r}")
    db = (
        Path(settings["db"]).expanduser()
        if settings.get("db")
        else paths.data_dir() / "hands.sqlite"
    )
    return Sources(accounts=accounts, timezone=timezone, views=views, db=db, user_config=used)


def describe(sources: Sources) -> str:
    """Human-readable summary of what was configured or detected."""
    lines = [
        f"user config: {sources.user_config or f'(none; would be read from {user_config_path()})'}",
        f"timezone:    {sources.timezone}",
        f"database:    {sources.db}",
        "accounts:" if sources.accounts else "accounts:    none found",
    ]
    for name, root in sources.accounts.items():
        lines.append(f"  {name}: {root}")
        for view, sub in sources.views.items():
            folder = root / sub
            n = len(list(folder.glob("*.xml"))) if folder.is_dir() else 0
            state = f"{n} files" if folder.is_dir() else "missing"
            lines.append(f"    {view:<11} {sub} ({state})")
    return "\n".join(lines)


def _read(path: Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        return tomllib.load(f)
