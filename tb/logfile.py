"""Append-only error logging to the platform user log directory."""

from __future__ import annotations

import logging
import traceback
from pathlib import Path

from platformdirs import user_log_dir

_LOG_DIR = Path(user_log_dir("terminalbuddy", appauthor=False))
_LOG_FILE = _LOG_DIR / "terminalbuddy.log"

_logger: logging.Logger | None = None


def _setup() -> logging.Logger:
    """Configure a file logger once."""
    global _logger
    if _logger is not None:
        return _logger
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    lg = logging.getLogger("terminalbuddy")
    lg.setLevel(logging.DEBUG)
    if not lg.handlers:
        fh = logging.FileHandler(_LOG_FILE, encoding="utf-8")
        fh.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s"),
        )
        lg.addHandler(fh)
    _logger = lg
    return lg


def log_exception(message: str, exc: BaseException) -> None:
    """Log a full traceback without printing to the user."""
    lg = _setup()
    lg.error("%s: %s", message, exc)
    lg.error(traceback.format_exc())
