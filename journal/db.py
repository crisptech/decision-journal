"""SQLite storage. Schema version 4: ``decisions``, append-only ``grade_history`` and ``tag_history``, and ``decision_tags``."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from .errors import JournalError

ENV_VAR = "DECISION_JOURNAL_DIR"
DB_FILENAME = "journal.db"
SCHEMA_VERSION = 4
MAX_TAG_LENGTH = 40
MIN_CONFIDENCE = 50
MAX_CONFIDENCE = 99
OUTCOMES = ("right", "partly", "wrong")
STATUSES = ("all", "open", "graded")

_DECISIONS_DDL = """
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
    deleted_at   TEXT,
    CHECK ((outcome IS NULL) = (graded_at IS NULL))
)
"""

_HISTORY_DDL = """
CREATE TABLE IF NOT EXISTS grade_history (
    id           INTEGER PRIMARY KEY,
    decision_id  INTEGER NOT NULL REFERENCES decisions(id),
    outcome      TEXT NOT NULL CHECK (outcome IN ('right', 'partly', 'wrong')),
    outcome_note TEXT,
    graded_at    TEXT NOT NULL
)
"""

_TAGS_DDL = """
CREATE TABLE IF NOT EXISTS decision_tags (
    decision_id  INTEGER NOT NULL REFERENCES decisions(id),
    tag          TEXT NOT NULL,
    PRIMARY KEY (decision_id, tag)
)
"""

_TAG_HISTORY_DDL = """
CREATE TABLE IF NOT EXISTS tag_history (
    id           INTEGER PRIMARY KEY,
    decision_id  INTEGER NOT NULL REFERENCES decisions(id),
    tag          TEXT NOT NULL,
    action       TEXT NOT NULL CHECK (action IN ('added', 'removed')),
    changed_at   TEXT NOT NULL
)
"""

# Columns read into Decision. deleted_at is deliberately not part of Decision.
_COLUMNS = (
    "id, title, reasoning, prediction, confidence, created_at, review_on, "
    "outcome, outcome_note, graded_at"
)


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


@dataclass(frozen=True)
class GradeEvent:
    outcome: str
    outcome_note: str | None
    graded_at: str


@dataclass(frozen=True)
class TagEvent:
    tag: str
    action: str
    changed_at: str


@dataclass(frozen=True)
class TagCount:
    tag: str
    decisions: int  # live decisions carrying the tag
    graded: int  # of those, how many have a grade

    @property
    def open(self) -> int:
        return self.decisions - self.graded


@dataclass(frozen=True)
class TagRename:
    old: str
    new: str
    decisions: int  # every decision that carried the old tag, deleted ones included
    deleted: int  # of those, how many are deleted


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
    """Open the journal, creating the folder and schema on first use, upgrading older files."""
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
    if version == SCHEMA_VERSION:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        if version == 0:
            conn.execute(_DECISIONS_DDL)
            conn.execute(_HISTORY_DDL)
            conn.execute(_TAGS_DDL)
            conn.execute(_TAG_HISTORY_DDL)
        elif version == 1:
            _migrate_v1_to_v2(conn)
            _migrate_v2_to_v3(conn)
            _migrate_v3_to_v4(conn)
        elif version == 2:
            _migrate_v2_to_v3(conn)
            _migrate_v3_to_v4(conn)
        elif version == 3:
            _migrate_v3_to_v4(conn)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def _migrate_v1_to_v2(conn: sqlite3.Connection) -> None:
    """Add deleted_at and the history table, and keep each existing grade as history."""
    conn.execute("ALTER TABLE decisions ADD COLUMN deleted_at TEXT")
    conn.execute(_HISTORY_DDL)
    conn.execute(
        "INSERT INTO grade_history (decision_id, outcome, outcome_note, graded_at) "
        "SELECT id, outcome, outcome_note, graded_at FROM decisions "
        "WHERE outcome IS NOT NULL ORDER BY id"
    )


def _migrate_v2_to_v3(conn: sqlite3.Connection) -> None:
    """Add the tags table. Decisions and grades are not touched."""
    conn.execute(_TAGS_DDL)


def _migrate_v3_to_v4(conn: sqlite3.Connection) -> None:
    """Add the tag history table. Nothing is backfilled, so earlier tag changes are not recorded."""
    conn.execute(_TAG_HISTORY_DDL)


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
    tags: Iterable[str] = (),
    now: datetime | None = None,
) -> int:
    title = _single_line(title, "title")
    prediction = _single_line(prediction, "--expect")
    check_confidence(confidence)
    tag_list = normalize_tags(tags)
    created_at = _utc_iso(now)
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
                created_at,
                review_on.isoformat(),
            ),
        )
        decision_id = int(cursor.lastrowid)
        _write_tags(conn, decision_id, tag_list)
        _record_tag_changes(conn, decision_id, (), tag_list, created_at)
    return decision_id


def get_decision(conn: sqlite3.Connection, decision_id: int) -> Decision | None:
    """A live decision by id, or None if it is missing or deleted."""
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM decisions WHERE id = ? AND deleted_at IS NULL",
        (decision_id,),
    ).fetchone()
    return _to_decision(row) if row is not None else None


def list_decisions(conn: sqlite3.Connection, status: str = "all", tag: str | None = None) -> list[Decision]:
    """Decisions, oldest first. ``status`` is "all", "open", "graded" or "deleted".

    "all", "open" and "graded" leave out deleted decisions. "deleted" lists only them.
    ``tag``, if given, keeps only the decisions with that tag, ignoring case.
    """
    where = {
        "all": "WHERE deleted_at IS NULL",
        "open": "WHERE deleted_at IS NULL AND outcome IS NULL",
        "graded": "WHERE deleted_at IS NULL AND outcome IS NOT NULL",
        "deleted": "WHERE deleted_at IS NOT NULL",
    }
    if status not in where:
        raise ValueError(f"unknown status {status!r}")
    clause = where[status]
    params: tuple[str, ...] = ()
    if tag is not None:
        clause += " AND id IN (SELECT decision_id FROM decision_tags WHERE tag = ?)"
        params = (normalize_tag(tag),)
    rows = conn.execute(f"SELECT {_COLUMNS} FROM decisions {clause} ORDER BY id", params).fetchall()
    return [_to_decision(row) for row in rows]


def normalize_tag(text: str) -> str:
    """A tag as it is stored: spaces collapsed, trimmed and case-folded, at most MAX_TAG_LENGTH characters."""
    tag = _single_line(text, "tag").casefold()
    if len(tag) > MAX_TAG_LENGTH:
        raise JournalError(f"tag must be {MAX_TAG_LENGTH} characters or fewer, got {len(tag)}")
    return tag


def normalize_tags(tags: Iterable[str] | None) -> list[str]:
    """Normalized tags with repeats removed, in the order given."""
    result: list[str] = []
    for text in tags or ():
        tag = normalize_tag(text)
        if tag not in result:
            result.append(tag)
    return result


def set_tags(
    conn: sqlite3.Connection, decision_id: int, tags: Iterable[str], now: datetime | None = None
) -> None:
    """Replace a live decision's tags with ``tags``. An empty list removes them all.

    Each tag added or removed is appended to ``tag_history``. A change that leaves the set as it was records nothing.
    """
    tag_list = normalize_tags(tags)
    changed_at = _utc_iso(now)
    with conn:
        found = conn.execute(
            "SELECT 1 FROM decisions WHERE id = ? AND deleted_at IS NULL", (decision_id,)
        ).fetchone()
        if found is None:
            raise missing_decision(decision_id)
        before = tags_of(conn, decision_id)
        conn.execute("DELETE FROM decision_tags WHERE decision_id = ?", (decision_id,))
        _write_tags(conn, decision_id, tag_list)
        _record_tag_changes(conn, decision_id, before, tag_list, changed_at)


def rename_tag(
    conn: sqlite3.Connection, old: str, new: str, now: datetime | None = None
) -> TagRename:
    """Rename a tag on every decision that carries it, deleted ones included.

    A decision that already has ``new`` keeps one copy of it. Each change goes to ``tag_history``.
    Every decision changes together, or none does.
    """
    old_tag, new_tag = normalize_tag(old), normalize_tag(new)
    if old_tag == new_tag:
        raise JournalError(f'the old and new tag are the same: "{old_tag}"')
    changed_at = _utc_iso(now)
    with conn:
        found = conn.execute(
            "SELECT t.decision_id, d.deleted_at IS NOT NULL "
            "FROM decision_tags AS t JOIN decisions AS d ON d.id = t.decision_id "
            "WHERE t.tag = ? ORDER BY t.decision_id",
            (old_tag,),
        ).fetchall()
        if not found:
            raise JournalError(f'no decision has the tag "{old_tag}"')
        for decision_id, _ in found:
            before = tags_of(conn, decision_id)
            after = {tag for tag in before if tag != old_tag} | {new_tag}
            conn.execute(
                "DELETE FROM decision_tags WHERE decision_id = ? AND tag = ?", (decision_id, old_tag)
            )
            conn.execute(
                "INSERT OR IGNORE INTO decision_tags (decision_id, tag) VALUES (?, ?)",
                (decision_id, new_tag),
            )
            _record_tag_changes(conn, decision_id, before, after, changed_at)
    return TagRename(
        old=old_tag,
        new=new_tag,
        decisions=len(found),
        deleted=sum(1 for _, is_deleted in found if is_deleted),
    )


def tags_of(conn: sqlite3.Connection, decision_id: int) -> tuple[str, ...]:
    """One decision's tags, sorted. Deleted decisions keep theirs."""
    rows = conn.execute(
        "SELECT tag FROM decision_tags WHERE decision_id = ? ORDER BY tag", (decision_id,)
    ).fetchall()
    return tuple(row[0] for row in rows)


def tags_by_id(conn: sqlite3.Connection) -> dict[int, tuple[str, ...]]:
    """Every decision's tags, sorted, keyed by decision id. Decisions without tags are left out."""
    found: dict[int, list[str]] = {}
    for decision_id, tag in conn.execute(
        "SELECT decision_id, tag FROM decision_tags ORDER BY decision_id, tag"
    ):
        found.setdefault(decision_id, []).append(tag)
    return {decision_id: tuple(tags) for decision_id, tags in found.items()}


def dump_decisions(conn: sqlite3.Connection) -> list[tuple[Decision, str | None]]:
    """Every decision, live and deleted, oldest first, each with its deleted_at (None when live)."""
    rows = conn.execute(f"SELECT {_COLUMNS}, deleted_at FROM decisions ORDER BY id").fetchall()
    return [
        (Decision(**{key: row[key] for key in row.keys() if key != "deleted_at"}), row["deleted_at"])
        for row in rows
    ]


def tag_counts(conn: sqlite3.Connection) -> list[TagCount]:
    """Every tag on a live decision, with how many live decisions carry it and how many are graded.

    Most-used first, then by name. Deleted decisions are left out.
    """
    rows = conn.execute(
        "SELECT t.tag, COUNT(*), SUM(d.outcome IS NOT NULL) "
        "FROM decision_tags AS t JOIN decisions AS d ON d.id = t.decision_id "
        "WHERE d.deleted_at IS NULL "
        "GROUP BY t.tag ORDER BY COUNT(*) DESC, t.tag"
    ).fetchall()
    return [TagCount(tag=tag, decisions=total, graded=graded or 0) for tag, total, graded in rows]


def tag_history(conn: sqlite3.Connection, decision_id: int) -> list[TagEvent]:
    """Every tag change on one decision, oldest first. Deleted decisions keep theirs."""
    rows = conn.execute(
        "SELECT tag, action, changed_at FROM tag_history WHERE decision_id = ? ORDER BY id",
        (decision_id,),
    ).fetchall()
    return [TagEvent(tag=row[0], action=row[1], changed_at=row[2]) for row in rows]


def _record_tag_changes(
    conn: sqlite3.Connection,
    decision_id: int,
    before: Iterable[str],
    after: Iterable[str],
    changed_at: str,
) -> None:
    """Append one history row per tag removed or added: removals first, each group sorted."""
    old, new = set(before), set(after)
    rows = [(decision_id, tag, "removed", changed_at) for tag in sorted(old - new)]
    rows += [(decision_id, tag, "added", changed_at) for tag in sorted(new - old)]
    conn.executemany(
        "INSERT INTO tag_history (decision_id, tag, action, changed_at) VALUES (?, ?, ?, ?)",
        rows,
    )


def _write_tags(conn: sqlite3.Connection, decision_id: int, tags: list[str]) -> None:
    conn.executemany(
        "INSERT INTO decision_tags (decision_id, tag) VALUES (?, ?)",
        [(decision_id, tag) for tag in tags],
    )


def search_decisions(conn: sqlite3.Connection, text: str) -> list[Decision]:
    """Live decisions whose title, prediction, reasoning, tag or any grade note contains ``text``.

    Ignores case, oldest first. Every grade's note is searched, so a note on an earlier grade counts.
    """
    needle = text.strip().casefold()
    if not needle:
        raise JournalError("find needs some text to search for, such as: journal find sam")
    notes: dict[int, list[str]] = {}
    for decision_id, note in conn.execute(
        "SELECT decision_id, outcome_note FROM grade_history WHERE outcome_note IS NOT NULL"
    ):
        notes.setdefault(decision_id, []).append(note.casefold())
    tags = tags_by_id(conn)
    return [
        decision
        for decision in list_decisions(conn, "all")
        if needle in decision.title.casefold()
        or needle in decision.prediction.casefold()
        or needle in (decision.reasoning or "").casefold()
        or any(needle in tag for tag in tags.get(decision.id, ()))
        or any(needle in note for note in notes.get(decision.id, ()))
    ]


def due_decisions(
    conn: sqlite3.Connection, today: date, horizon: date | None = None, tag: str | None = None
) -> list[Decision]:
    """Ungraded live decisions whose review date is on or before the horizon (today by default), soonest first.

    ``tag``, if given, keeps only the decisions with that tag, ignoring case.
    """
    cutoff = horizon or today
    clause = "WHERE deleted_at IS NULL AND outcome IS NULL AND review_on <= ?"
    params: tuple[str, ...] = (cutoff.isoformat(),)
    if tag is not None:
        clause += " AND id IN (SELECT decision_id FROM decision_tags WHERE tag = ?)"
        params = (cutoff.isoformat(), normalize_tag(tag))
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM decisions {clause} ORDER BY review_on, id", params
    ).fetchall()
    return [_to_decision(row) for row in rows]


def grade_decision(
    conn: sqlite3.Connection,
    decision_id: int,
    outcome: str,
    note: str | None = None,
    now: datetime | None = None,
) -> Decision:
    """Record a grade, or change an earlier one. The latest grade counts; every grade is kept."""
    if outcome not in OUTCOMES:
        raise JournalError(f"outcome must be right, partly or wrong, got {outcome!r}")
    graded_at = _utc_iso(now)
    note_text = _optional_text(note)
    with conn:
        cursor = conn.execute(
            "UPDATE decisions SET outcome = ?, outcome_note = ?, graded_at = ? "
            "WHERE id = ? AND deleted_at IS NULL",
            (outcome, note_text, graded_at, decision_id),
        )
        if cursor.rowcount == 0:
            raise missing_decision(decision_id)
        conn.execute(
            "INSERT INTO grade_history (decision_id, outcome, outcome_note, graded_at) "
            "VALUES (?, ?, ?, ?)",
            (decision_id, outcome, note_text, graded_at),
        )
    graded = get_decision(conn, decision_id)
    assert graded is not None
    return graded


def grade_history(conn: sqlite3.Connection, decision_id: int) -> list[GradeEvent]:
    """Every grade recorded for a decision, oldest first."""
    rows = conn.execute(
        "SELECT outcome, outcome_note, graded_at FROM grade_history "
        "WHERE decision_id = ? ORDER BY id",
        (decision_id,),
    ).fetchall()
    return [GradeEvent(row["outcome"], row["outcome_note"], row["graded_at"]) for row in rows]


def edit_decision(
    conn: sqlite3.Connection,
    decision_id: int,
    *,
    title: str | None = None,
    prediction: str | None = None,
    reasoning: str | None = None,
    review_on: date | None = None,
) -> Decision:
    """Change the words or the review date. Confidence and grades are never touched here."""
    changes: dict[str, str | None] = {}
    if title is not None:
        changes["title"] = _single_line(title, "title")
    if prediction is not None:
        changes["prediction"] = _single_line(prediction, "--expect")
    if reasoning is not None:
        changes["reasoning"] = _optional_text(reasoning)
    if review_on is not None:
        changes["review_on"] = review_on.isoformat()
    if not changes:
        raise JournalError(
            "nothing to change: give --title, --expect, --reasoning, --tag, --clear-tags or a review date"
        )
    # Column names come from the fixed keys above, never from user input.
    assignments = ", ".join(f"{column} = ?" for column in changes)
    with conn:
        cursor = conn.execute(
            f"UPDATE decisions SET {assignments} WHERE id = ? AND deleted_at IS NULL",
            (*changes.values(), decision_id),
        )
        if cursor.rowcount == 0:
            raise missing_decision(decision_id)
    edited = get_decision(conn, decision_id)
    assert edited is not None
    return edited


def delete_decision(
    conn: sqlite3.Connection,
    decision_id: int,
    now: datetime | None = None,
) -> Decision:
    """Soft delete: hide the decision from lists, due, export and stats. The row stays."""
    existing = get_decision(conn, decision_id)
    if existing is None:
        raise missing_decision(decision_id)
    with conn:
        conn.execute(
            "UPDATE decisions SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
            (_utc_iso(now), decision_id),
        )
    return existing


def restore_decision(conn: sqlite3.Connection, decision_id: int) -> Decision:
    """Bring a deleted decision back. Its grades and grade history are left as they were."""
    row = conn.execute("SELECT deleted_at FROM decisions WHERE id = ?", (decision_id,)).fetchone()
    if row is None:
        raise JournalError(
            f"no deleted decision with id {decision_id}. Only deleted decisions can be restored."
        )
    if row["deleted_at"] is None:
        raise JournalError(
            f"decision {decision_id} is not deleted, so there is nothing to restore."
        )
    with conn:
        conn.execute(
            "UPDATE decisions SET deleted_at = NULL WHERE id = ? AND deleted_at IS NOT NULL",
            (decision_id,),
        )
    restored = get_decision(conn, decision_id)
    assert restored is not None
    return restored


def missing_decision(decision_id: int) -> JournalError:
    """The error for an id that is missing or deleted, with the way to find ids."""
    return JournalError(f"no decision with id {decision_id}. Run journal list to see ids.")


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
