"""Persist the last generated shell command for `tb copy`."""

from __future__ import annotations

from pathlib import Path

from platformdirs import user_data_dir

_LAST_PATH = Path(user_data_dir("terminalbuddy", appauthor=False)) / "last_generated.txt"


def save_last_generated(command: str) -> None:
    """Write the most recently generated command to user data storage."""
    _LAST_PATH.parent.mkdir(parents=True, exist_ok=True)
    _LAST_PATH.write_text(command.strip(), encoding="utf-8")


def read_last_generated() -> str | None:
    """Read the last generated command, or None if missing."""
    if not _LAST_PATH.is_file():
        return None
    try:
        return _LAST_PATH.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None
