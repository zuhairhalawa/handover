"""Where the project's local files live: ``.meko_usage.json``, ``runs/`` and ``research/``.

They are anchored to the project root (the folder holding this project's ``pyproject.toml``), not to the
current folder, so running a command from a subfolder never starts a fresh lifetime budget file.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT_ENV = "HANDOVER_ROOT"  # an explicit root (tests use it)
PROJECT_NAME = "handover"


def _is_root(folder: Path) -> bool:
    try:
        text = (folder / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return False
    return f'name = "{PROJECT_NAME}"' in text


def _search_up(start: Path) -> Path | None:
    for folder in (start, *start.parents):
        if _is_root(folder):
            return folder
    return None


def project_root() -> Path:
    """``$HANDOVER_ROOT``; else the handover project above this package (an editable install); else the
    first folder from the current one upward holding the handover ``pyproject.toml``; else the current folder."""
    if env := os.environ.get(ROOT_ENV):
        return Path(env)
    return _search_up(Path(__file__).resolve().parent) or _search_up(Path.cwd().resolve()) or Path.cwd()


def runs_dir() -> Path:
    return project_root() / "runs"


def research_dir() -> Path:
    return project_root() / "research"


def usage_file() -> Path:
    return project_root() / ".meko_usage.json"


def billing_usage_file() -> Path:
    return project_root() / ".meko_usage_billing.json"
