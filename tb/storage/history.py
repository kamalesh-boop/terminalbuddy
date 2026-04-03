"""SQLite-backed command history using platformdirs user data directory."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from platformdirs import user_data_dir
from sqlite_utils import Database

DATA_DIR = Path(user_data_dir("terminalbuddy", appauthor=False))
DB_PATH = DATA_DIR / "history.db"

STDERR_MARKER = "\n--- TB_STDERR ---\n"


@dataclass
class HistoryEntry:
    """One row of command history with optional AI context and stderr for failures."""

    id: int | None
    timestamp: str
    input_text: str | None
    command: str
    explanation: str | None
    exit_code: int | None
    was_fixed: int
    provider: str | None
    shell: str | None


_db: Database | None = None


def _ensure_db() -> Database:
    """Open a single shared SQLite database handle (avoids Windows locking)."""
    global _db
    if _db is not None:
        return _db
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = Database(DB_PATH)
    if hasattr(db, "conn") and db.conn is not None:
        db.conn.execute("PRAGMA journal_mode=WAL")
        db.conn.execute("PRAGMA busy_timeout=8000")
    if "history" not in db.table_names():
        db["history"].create(
            {
                "id": int,
                "timestamp": str,
                "input_text": str,
                "command": str,
                "explanation": str,
                "exit_code": int,
                "was_fixed": int,
                "provider": str,
                "shell": str,
            },
            pk="id",
            if_not_exists=True,
        )
        db["history"].create_index(["timestamp"], if_not_exists=True)
    _db = db
    return db


def _split_explanation(raw: str | None) -> tuple[str | None, str | None]:
    """Split stored explanation into AI text and stderr if present."""
    if not raw:
        return None, None
    if STDERR_MARKER in raw:
        parts = raw.split(STDERR_MARKER, 1)
        return parts[0].strip() or None, parts[1] if len(parts) > 1 else None
    return raw, None


def format_explanation_with_stderr(ai_explanation: str | None, stderr: str | None) -> str | None:
    """Combine AI explanation and stderr for storage when a command fails."""
    if stderr:
        base = (ai_explanation or "").strip()
        return base + STDERR_MARKER + stderr
    return ai_explanation


def get_stderr_from_entry(explanation: str | None) -> str | None:
    """Extract stderr blob from a stored explanation field."""
    _, err = _split_explanation(explanation)
    return err


def add_entry(entry: HistoryEntry) -> None:
    """Insert a history row."""
    db = _ensure_db()
    table = db["history"]
    row: dict[str, Any] = {
        "timestamp": entry.timestamp,
        "input_text": entry.input_text,
        "command": entry.command,
        "explanation": entry.explanation,
        "exit_code": entry.exit_code,
        "was_fixed": entry.was_fixed,
        "provider": entry.provider,
        "shell": entry.shell,
    }
    if entry.id is not None:
        row["id"] = entry.id
    table.insert(row)


def _row_to_entry(row: dict[str, Any]) -> HistoryEntry:
    """Convert a sqlite row dict to HistoryEntry."""
    return HistoryEntry(
        id=row.get("id"),
        timestamp=str(row["timestamp"]),
        input_text=row.get("input_text"),
        command=str(row["command"]),
        explanation=row.get("explanation"),
        exit_code=row.get("exit_code"),
        was_fixed=int(row.get("was_fixed") or 0),
        provider=row.get("provider"),
        shell=row.get("shell"),
    )


def get_recent(limit: int = 20) -> list[HistoryEntry]:
    """Return the most recent history entries, newest first."""
    db = _ensure_db()
    rows = list(
        db.query(
            "SELECT * FROM history ORDER BY datetime(timestamp) DESC LIMIT ?",
            [limit],
        )
    )
    return [_row_to_entry(dict(r)) for r in rows]


def get_last_failed() -> HistoryEntry | None:
    """Return the most recent entry with a non-zero exit code, if any."""
    db = _ensure_db()
    rows = list(
        db.query(
            "SELECT * FROM history WHERE exit_code IS NOT NULL AND exit_code != 0 "
            "ORDER BY datetime(timestamp) DESC LIMIT 1",
        )
    )
    if not rows:
        return None
    return _row_to_entry(dict(rows[0]))


def get_last_command() -> HistoryEntry | None:
    """Return the most recent history entry regardless of status."""
    db = _ensure_db()
    rows = list(
        db.query(
            "SELECT * FROM history ORDER BY datetime(timestamp) DESC LIMIT 1",
        )
    )
    if not rows:
        return None
    return _row_to_entry(dict(rows[0]))


def search_history(query: str) -> list[HistoryEntry]:
    """Search command and input text (case-insensitive substring)."""
    db = _ensure_db()
    q = f"%{query}%"
    rows = list(
        db.query(
            "SELECT * FROM history WHERE input_text LIKE ? COLLATE NOCASE "
            "OR command LIKE ? COLLATE NOCASE ORDER BY datetime(timestamp) DESC",
            [q, q],
        )
    )
    return [_row_to_entry(dict(r)) for r in rows]


def clear_history() -> None:
    """Remove all rows from the history table."""
    db = _ensure_db()
    db.execute("DELETE FROM history")


def get_stats() -> dict[str, Any]:
    """Aggregate statistics for display."""
    db = _ensure_db()
    total = db.execute("SELECT COUNT(*) FROM history").fetchone()[0]
    success_rows = list(
        db.query(
            "SELECT COUNT(*) AS c FROM history WHERE exit_code = 0",
        )
    )
    success = success_rows[0]["c"] if success_rows else 0
    failed_rows = list(
        db.query(
            "SELECT COUNT(*) AS c FROM history WHERE exit_code IS NOT NULL AND exit_code != 0",
        )
    )
    failed = failed_rows[0]["c"] if failed_rows else 0
    with_code = success + failed
    rate = (success / with_code * 100.0) if with_code else 0.0

    # Top commands by frequency
    top_rows = list(
        db.query(
            "SELECT command, COUNT(*) AS cnt FROM history GROUP BY command ORDER BY cnt DESC LIMIT 5",
        )
    )
    top_commands = [(r["command"], r["cnt"]) for r in top_rows]

    # Provider counts
    prov_rows = list(
        db.query(
            "SELECT provider, COUNT(*) AS cnt FROM history WHERE provider IS NOT NULL "
            "GROUP BY provider ORDER BY cnt DESC",
        )
    )
    favorite_provider = prov_rows[0]["provider"] if prov_rows else None

    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = now - timedelta(days=7)

    def count_since(iso_start: str) -> int:
        r = list(db.query("SELECT COUNT(*) AS c FROM history WHERE timestamp >= ?", [iso_start]))
        return r[0]["c"] if r else 0

    today_iso = today_start.isoformat()
    week_iso = week_start.isoformat()

    return {
        "total": total,
        "success": success,
        "failed": failed,
        "success_rate": rate,
        "top_commands": top_commands,
        "favorite_provider": favorite_provider,
        "commands_today": count_since(today_iso),
        "commands_this_week": count_since(week_iso),
    }


def trim_to_max(max_entries: int) -> None:
    """Delete oldest rows so at most max_entries remain."""
    if max_entries <= 0:
        return
    db = _ensure_db()
    row = db.execute("SELECT COUNT(*) FROM history").fetchone()
    total = row[0] if row else 0
    excess = total - max_entries
    if excess <= 0:
        return
    db.execute(
        "DELETE FROM history WHERE id IN ("
        "SELECT id FROM history ORDER BY datetime(timestamp) ASC LIMIT ?)",
        [excess],
    )
