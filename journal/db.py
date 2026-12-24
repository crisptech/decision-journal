"""SQLite storage: one file, schema version 1, a single ``decisions`` table."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from .errors import JournalError

ENV_VAR = "DECISION_JOURNAL_DIR"
DB_FILENAME = "journal.db"
SCHEMA_VERSION = 1
MIN_CONFIDENCE = 50
MAX_CONFIDENCE = 99
OUTCOMES = ("right", "partly", "wrong")
STATUSES = ("all", "open", "graded")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id           INTEGER PRIMARY KEY,
    title        TEXT NOT NULL,
    reasoning    TEXT,
    prediction   TEXT NOT NULL,
    confidence   INTEGER NOT NULL CHECK (confidence BETWEEN 50 AND 99),
    created_at   TEXT NOT NULL,
    review_on    TEXT NOT NULL,
    outcome      TEXT CHECK (outcome IN ('right', 'partly', 'wrong')),
    outcome_note TEXT,
    graded_at    TEXT,
    CHECK ((outcome IS NULL) = (graded_at IS NULL))
)
"""


@dataclass(frozen=True)
class Decision:
    id: int
    title: str
    reasoning: str | None
    prediction: str
    confidence: int
    created_at: str
    review_on: str
    outcome: str | None
    outcome_note: str | None
    graded_at: str | None

    @property
    def is_graded(self) -> bool:
        return self.outcome is not None


def default_journal_dir() -> Path:
    """The folder used when DECISION_JOURNAL_DIR is not set."""
    return _data_root() / "DecisionJournal"


def _data_root() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data)
    return Path.home() / ".local" / "share"


def journal_dir() -> Path:
    override = os.environ.get(ENV_VAR, "").strip()
    if override:
        return Path(override).expanduser()
    return default_journal_dir()


def db_path() -> Path:
    return journal_dir() / DB_FILENAME


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open the journal, creating the folder and schema on first use."""
    target = Path(path) if path is not None else db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    try:
        _ensure_schema(conn, target)
    except BaseException:
        conn.close()
        raise
    return conn


def _ensure_schema(conn: sqlite3.Connection, target: Path) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise JournalError(
            f"{target} was written by a newer version of decision journal "
            f"(schema {version}); update the tool to read it"
        )
    if version == 0:
        with conn:
            conn.execute(_SCHEMA)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def check_confidence(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise JournalError(f"confidence must be a whole number from 50 to 99, got {value!r}")
    if not MIN_CONFIDENCE <= value <= MAX_CONFIDENCE:
        raise JournalError(
            f"confidence {value} is outside 50 to 99 (below 50 you would just flip the claim)"
        )
    return value


def add_decision(
    conn: sqlite3.Connection,
    *,
    title: str,
    prediction: str,
    confidence: int,
    review_on: date,
    reasoning: str | None = None,
    now: datetime | None = None,
) -> int:
    title = _single_line(title, "title")
    prediction = _single_line(prediction, "--expect")
    check_confidence(confidence)
    with conn:
        cursor = conn.execute(
            "INSERT INTO decisions "
            "(title, reasoning, prediction, confidence, created_at, review_on) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                title,
                _optional_text(reasoning),
                prediction,
                confidence,
                _utc_iso(now),
                review_on.isoformat(),
            ),
        )
    return int(cursor.lastrowid)


def get_decision(conn: sqlite3.Connection, decision_id: int) -> Decision | None:
    row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
    return _to_decision(row) if row is not None else None


def list_decisions(conn: sqlite3.Connection, status: str = "all") -> list[Decision]:
    """All decisions, oldest first. ``status`` is "all", "open" or "graded"."""
    where = {
        "all": "",
        "open": "WHERE outcome IS NULL",
        "graded": "WHERE outcome IS NOT NULL",
    }
    if status not in where:
        raise ValueError(f"unknown status {status!r}")
    rows = conn.execute(f"SELECT * FROM decisions {where[status]} ORDER BY id").fetchall()
    return [_to_decision(row) for row in rows]


def due_decisions(conn: sqlite3.Connection, today: date) -> list[Decision]:
    """Ungraded decisions whose review date is today or earlier, soonest first."""
    rows = conn.execute(
        "SELECT * FROM decisions WHERE outcome IS NULL AND review_on <= ? "
        "ORDER BY review_on, id",
        (today.isoformat(),),
    ).fetchall()
    return [_to_decision(row) for row in rows]


def grade_decision(
    conn: sqlite3.Connection,
    decision_id: int,
    outcome: str,
    note: str | None = None,
    now: datetime | None = None,
) -> Decision:
    """Record how a decision turned out. Grades are final in v1."""
    if outcome not in OUTCOMES:
        raise JournalError(f"outcome must be right, partly or wrong, got {outcome!r}")
    with conn:
        cursor = conn.execute(
            "UPDATE decisions SET outcome = ?, outcome_note = ?, graded_at = ? "
            "WHERE id = ? AND outcome IS NULL",
            (outcome, _optional_text(note), _utc_iso(now), decision_id),
        )
        if cursor.rowcount == 0:
            existing = get_decision(conn, decision_id)
            if existing is None:
                raise JournalError(f"no decision with id {decision_id}")
            raise JournalError(
                f"decision {decision_id} is already graded as {existing.outcome}; "
                "grades are final in this version"
            )
    graded = get_decision(conn, decision_id)
    assert graded is not None
    return graded


def _to_decision(row: sqlite3.Row) -> Decision:
    return Decision(**{key: row[key] for key in row.keys()})


def _single_line(value: str, label: str) -> str:
    text = " ".join(value.split())
    if not text:
        raise JournalError(f"{label} cannot be empty")
    return text


def _optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


def _utc_iso(now: datetime | None) -> str:
    moment = now if now is not None else datetime.now(timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")
