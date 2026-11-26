"""Where hand histories live (``configs/sources.toml``) and which view (cash/tournament) to read."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO_ROOT / "configs" / "sources.toml"


@dataclass(frozen=True)
class Sources:
    hero: str
    history_root: Path
    timezone: str
    views: dict[str, str]  # view name -> subfolder of history_root
    db: Path

    def folder(self, view: str) -> Path:
        if view not in self.views:
            raise ValueError(f"unknown view {view!r}; choose from {sorted(self.views)}")
        return self.history_root / self.views[view]

    def files(self, view: str) -> list[Path]:
        """Session files for a view, oldest name first (session codes increase over time)."""
        folder = self.folder(view)
        if not folder.is_dir():
            raise FileNotFoundError(f"{view} folder not found: {folder}")
        return sorted(folder.glob("*.xml"), key=lambda p: (len(p.stem), p.stem))


def load_sources(path: str | Path = DEFAULT_CONFIG) -> Sources:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    views = {name: v["subdir"] for name, v in data.get("views", {}).items()}
    if not views:
        raise ValueError(f"{path}: no [views.*] tables")
    return Sources(
        hero=data["hero"],
        history_root=Path(data["history_root"]),
        timezone=data.get("timezone", "America/Toronto"),
        views=views,
        db=REPO_ROOT / data.get("db", "data/hands.sqlite"),
    )
