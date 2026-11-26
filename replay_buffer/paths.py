"""Per-machine locations and settings, found rather than hard-coded.

- where the poker client writes hand histories (one folder per screen name)
- where our config and data live (platform conventions)
- the local IANA timezone (hand-history timestamps are local time)

Works natively on Windows and on Linux/WSL (where the client's folder is under /mnt/c).
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

log = logging.getLogger("replay_buffer")

APP = "replay-buffer"
WSL_USERS = Path("/mnt/c/Users")


def is_windows() -> bool:
    return sys.platform == "win32"


# ------------------------------------------------------------ our own files


def config_dir() -> Path:
    """%APPDATA%\\replay-buffer on Windows, else $XDG_CONFIG_HOME/replay-buffer (~/.config)."""
    if is_windows():
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / APP


def data_dir() -> Path:
    """%LOCALAPPDATA%\\replay-buffer on Windows, else $XDG_DATA_HOME/replay-buffer."""
    if is_windows():
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP


# ------------------------------------------------------------ the poker client


def local_appdata_dirs() -> list[Path]:
    """Candidate Windows %LOCALAPPDATA% folders: the real one on Windows, every user's from WSL."""
    if is_windows():
        env = os.environ.get("LOCALAPPDATA")
        return [Path(env)] if env else []
    if not WSL_USERS.is_dir():
        return []
    skip = {"Public", "Default", "Default User", "All Users"}
    try:
        users = sorted(p for p in WSL_USERS.iterdir() if p.name not in skip)
    except OSError:
        return []
    return [u / "AppData" / "Local" for u in users if _is_dir(u / "AppData" / "Local")]


def find_accounts(client_dir: str, roots: list[Path] | None = None) -> dict[str, Path]:
    """Screen name -> ``.../data/<screen name>/History/Data`` for every account on this machine."""
    accounts: dict[str, Path] = {}
    for base in roots if roots is not None else local_appdata_dirs():
        data = base / client_dir / "data"
        try:
            children = sorted(data.iterdir())
        except OSError:
            continue
        for child in children:
            history = child / "History" / "Data"
            if _is_dir(history):
                accounts.setdefault(child.name, history)
    return accounts


def _is_dir(path: Path) -> bool:
    """is_dir() that treats unreadable folders (e.g. another Windows user's) as absent."""
    try:
        return path.is_dir()
    except OSError:
        return False


# ------------------------------------------------------------ timezone


def local_timezone() -> str:
    """The machine's IANA timezone name, e.g. "America/Toronto". Falls back to "UTC"."""
    candidates: list[str] = []
    tz_env = os.environ.get("TZ", "").lstrip(":")
    if tz_env:
        candidates.append(tz_env)
    etc_timezone = Path("/etc/timezone")
    if etc_timezone.is_file():
        candidates.append(etc_timezone.read_text().strip())
    localtime = Path("/etc/localtime")
    if localtime.is_symlink():
        target = str(localtime.resolve())
        if "zoneinfo/" in target:
            candidates.append(target.split("zoneinfo/", 1)[1])
    if is_windows():
        try:  # optional; only needed for the native Windows build
            import tzlocal  # type: ignore[import-untyped,import-not-found,unused-ignore]

            candidates.append(tzlocal.get_localzone_name())
        except Exception:
            pass
    for name in candidates:
        if valid_timezone(name):
            return name
    log.warning("could not detect the local timezone; using UTC (set `timezone` in the config)")
    return "UTC"


def valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True
