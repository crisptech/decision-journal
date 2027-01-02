import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from journal import db
from journal.errors import JournalError

TODAY = date(2026, 12, 24)
NOW = datetime(2026, 12, 24, 9, 30, tzinfo=timezone.utc)


def _add(conn, title="Hire Sam", confidence=70, review_on=TODAY + timedelta(days=90), **kwargs):
    return db.add_decision(
        conn,
        title=title,
        prediction=kwargs.pop("prediction", "offer accepted"),
        confidence=confidence,
        review_on=review_on,
        now=kwargs.pop("now", NOW),
        **kwargs,
    )


def test_connect_creates_folder_and_schema(tmp_path):
    target = tmp_path / "nested" / "folder" / "journal.db"
    conn = db.connect(target)
    try:
        assert target.exists()
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
        columns = [row[1] for row in conn.execute("PRAGMA table_info(decisions)")]
        assert columns == [
            "id",
            "title",
            "reasoning",
            "prediction",
            "confidence",
            "created_at",
            "review_on",
            "outcome",
            "outcome_note",
            "graded_at",
            "deleted_at",
        ]
    finally:
        conn.close()


def test_journal_dir_follows_the_environment_variable(monkeypatch, tmp_path):
    monkeypatch.setenv(db.ENV_VAR, str(tmp_path / "elsewhere"))
    assert db.journal_dir() == tmp_path / "elsewhere"
    assert db.db_path() == tmp_path / "elsewhere" / "journal.db"


def test_data_root_uses_localappdata_on_windows(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    assert db._data_root() == tmp_path / "Local"


def test_data_root_falls_back_to_dot_local_share_without_localappdata(monkeypatch, tmp_path):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(db.Path, "home", classmethod(lambda cls: tmp_path))
    assert db._data_root() == tmp_path / ".local" / "share"


def test_default_folder_is_refused_in_tests(monkeypatch):
    # conftest turns any use of the real default folder into a test failure.
    monkeypatch.delenv(db.ENV_VAR)
    with pytest.raises(pytest.fail.Exception, match="real default journal folder"):
        db.journal_dir()


def test_add_returns_ids_and_stores_fields(conn):
    first = _add(conn, title="Hire Sam", prediction="offer accepted", confidence=70)
    second = _add(conn, title="Switch vendor", confidence=99, review_on=date(2027, 3, 1))
    assert (first, second) == (1, 2)

    stored = db.get_decision(conn, 1)
    assert stored.title == "Hire Sam"
    assert stored.prediction == "offer accepted"
    assert stored.confidence == 70
    assert stored.review_on == "2027-03-24"
    assert stored.reasoning is None
    assert stored.outcome is None
    assert stored.is_graded is False


def test_created_at_is_utc_iso_text(conn):
    _add(conn)
    created = db.get_decision(conn, 1).created_at
    assert created == "2026-12-24T09:30:00+00:00"
    assert datetime.fromisoformat(created).utcoffset() == timedelta(0)


def test_reasoning_is_stored_when_given(conn):
    _add(conn, reasoning="  team is short-handed  ")
    assert db.get_decision(conn, 1).reasoning == "team is short-handed"


def test_title_whitespace_is_normalised(conn):
    _add(conn, title="  Hire\n  Sam  ")
    assert db.get_decision(conn, 1).title == "Hire Sam"


def test_unicode_titles_round_trip(conn):
    _add(conn, title="Café move: decided")
    assert db.get_decision(conn, 1).title == "Café move: decided"


@pytest.mark.parametrize("confidence", [49, 0, 100, -70])
def test_confidence_outside_50_to_99_is_refused(conn, confidence):
    with pytest.raises(JournalError, match="outside 50 to 99"):
        _add(conn, confidence=confidence)
    assert db.list_decisions(conn) == []


@pytest.mark.parametrize("confidence", [50, 99])
def test_confidence_bounds_are_accepted(conn, confidence):
    _add(conn, confidence=confidence)
    assert db.get_decision(conn, 1).confidence == confidence


def test_confidence_must_be_an_integer(conn):
    with pytest.raises(JournalError, match="whole number"):
        _add(conn, confidence=70.5)


def test_database_also_refuses_bad_confidence(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO decisions (title, prediction, confidence, created_at, review_on) "
            "VALUES ('t', 'p', 49, 'x', '2027-01-01')"
        )


@pytest.mark.parametrize("title", ["", "   "])
def test_empty_title_is_refused(conn, title):
    with pytest.raises(JournalError, match="title cannot be empty"):
        _add(conn, title=title)


def test_empty_expectation_is_refused(conn):
    with pytest.raises(JournalError, match="--expect cannot be empty"):
        _add(conn, prediction="  ")


def test_grade_records_outcome_note_and_time(conn):
    _add(conn)
    graded = db.grade_decision(conn, 1, "partly", note="  mostly on time ", now=NOW + timedelta(days=90))
    assert graded.outcome == "partly"
    assert graded.outcome_note == "mostly on time"
    assert graded.graded_at == "2027-03-24T09:30:00+00:00"
    assert graded.is_graded is True


def test_grade_without_note_leaves_note_empty(conn):
    _add(conn)
    graded = db.grade_decision(conn, 1, "right", note="   ", now=NOW)
    assert graded.outcome_note is None


def test_regrade_replaces_the_latest_grade_and_keeps_every_grade(conn):
    _add(conn)
    db.grade_decision(conn, 1, "right", note="first read", now=NOW)
    regraded = db.grade_decision(conn, 1, "wrong", note="on reflection", now=NOW + timedelta(days=1))
    assert regraded.outcome == "wrong"
    assert regraded.outcome_note == "on reflection"
    assert regraded.graded_at == "2026-12-25T09:30:00+00:00"
    history = db.grade_history(conn, 1)
    assert [(event.outcome, event.outcome_note) for event in history] == [
        ("right", "first read"),
        ("wrong", "on reflection"),
    ]


def test_grading_unknown_id_is_refused(conn):
    with pytest.raises(JournalError, match="no decision with id 42"):
        db.grade_decision(conn, 42, "right", now=NOW)


def test_grading_with_unknown_outcome_is_refused(conn):
    _add(conn)
    with pytest.raises(JournalError, match="right, partly or wrong"):
        db.grade_decision(conn, 1, "maybe", now=NOW)


def test_list_filters_by_status(conn):
    _add(conn, title="one")
    _add(conn, title="two")
    _add(conn, title="three")
    db.grade_decision(conn, 2, "wrong", now=NOW)

    assert [d.title for d in db.list_decisions(conn)] == ["one", "two", "three"]
    assert [d.title for d in db.list_decisions(conn, "open")] == ["one", "three"]
    assert [d.title for d in db.list_decisions(conn, "graded")] == ["two"]
    db.delete_decision(conn, 3, now=NOW)
    assert [d.title for d in db.list_decisions(conn)] == ["one", "two"]
    assert [d.title for d in db.list_decisions(conn, "deleted")] == ["three"]
    with pytest.raises(ValueError):
        db.list_decisions(conn, "archived")


def test_search_matches_title_prediction_and_reasoning_ignoring_case(conn):
    _add(conn, title="Hire Sam", prediction="offer accepted")
    _add(conn, title="Switch vendor", prediction="costs drop", reasoning="Sam reviewed the quote")
    _add(conn, title="Move office", prediction="staff stay calm", reasoning="lease ends in May")

    assert [d.title for d in db.search_decisions(conn, "sam")] == ["Hire Sam", "Switch vendor"]
    assert [d.title for d in db.search_decisions(conn, "OFFER")] == ["Hire Sam"]
    assert [d.title for d in db.search_decisions(conn, "stay calm")] == ["Move office"]
    assert [d.title for d in db.search_decisions(conn, "lease")] == ["Move office"]
    assert [d.title for d in db.search_decisions(conn, "  sam ")] == ["Hire Sam", "Switch vendor"]
    assert db.search_decisions(conn, "nothing like this") == []


def test_search_folds_case_for_accented_text(conn):
    _add(conn, title="Café move")
    assert [d.title for d in db.search_decisions(conn, "CAFÉ")] == ["Café move"]


def test_search_matches_grade_notes_and_skips_deleted_decisions(conn):
    _add(conn, title="Hire Sam")
    _add(conn, title="Hire Pat")
    db.delete_decision(conn, 2, now=NOW)
    db.grade_decision(conn, 1, "right", note="Sam stayed on", now=NOW)

    assert [d.title for d in db.search_decisions(conn, "hire")] == ["Hire Sam"]
    assert [d.title for d in db.search_decisions(conn, "stayed on")] == ["Hire Sam"]
    assert db.search_decisions(conn, "hire pat") == []


def test_search_finds_a_note_from_an_earlier_grade(conn):
    _add(conn, title="Hire Sam")
    db.grade_decision(conn, 1, "partly", note="slow start", now=NOW)
    db.grade_decision(conn, 1, "right", note="came good", now=NOW)

    assert [d.title for d in db.search_decisions(conn, "slow start")] == ["Hire Sam"]
    assert [d.title for d in db.search_decisions(conn, "came good")] == ["Hire Sam"]


@pytest.mark.parametrize("text", ["", "   "])
def test_search_refuses_blank_text(conn, text):
    with pytest.raises(JournalError, match="needs some text"):
        db.search_decisions(conn, text)


def test_due_returns_open_decisions_whose_review_day_has_arrived(conn):
    _add(conn, title="due today", review_on=TODAY)
    _add(conn, title="due last week", review_on=TODAY - timedelta(days=7))
    _add(conn, title="tomorrow", review_on=TODAY + timedelta(days=1))
    _add(conn, title="already graded", review_on=TODAY)
    db.grade_decision(conn, 4, "right", now=NOW)

    due = db.due_decisions(conn, TODAY)
    assert [d.title for d in due] == ["due last week", "due today"]


def test_due_with_a_horizon_includes_decisions_coming_up(conn):
    _add(conn, title="due today", review_on=TODAY)
    _add(conn, title="in three days", review_on=TODAY + timedelta(days=3))
    _add(conn, title="in ten days", review_on=TODAY + timedelta(days=10))
    _add(conn, title="coming up, graded", review_on=TODAY + timedelta(days=2))
    db.grade_decision(conn, 4, "right", now=NOW)

    due = db.due_decisions(conn, TODAY, TODAY + timedelta(days=7))
    assert [d.title for d in due] == ["due today", "in three days"]


def test_tag_counts_counts_live_decisions_and_their_grades(conn):
    shared = _add(conn, title="shared", review_on=TODAY, tags=["client", "hiring"])
    db.grade_decision(conn, shared, "right", now=NOW)
    _add(conn, title="client open", review_on=TODAY, tags=["client"])
    gone = _add(conn, title="gone", review_on=TODAY, tags=["archive"])
    db.delete_decision(conn, gone, now=NOW)

    counts = {count.tag: count for count in db.tag_counts(conn)}
    assert (counts["client"].decisions, counts["client"].graded, counts["client"].open) == (2, 1, 1)
    assert (counts["hiring"].decisions, counts["hiring"].graded, counts["hiring"].open) == (1, 1, 0)
    assert "archive" not in counts


def test_tag_counts_is_sorted_by_decisions_then_name(conn):
    _add(conn, title="hiring", review_on=TODAY, tags=["hiring"])
    _add(conn, title="client a", review_on=TODAY, tags=["client"])
    _add(conn, title="client b", review_on=TODAY, tags=["client"])
    assert [count.tag for count in db.tag_counts(conn)] == ["client", "hiring"]


def test_tag_counts_is_empty_when_no_decision_has_a_tag(conn):
    _add(conn, title="untagged", review_on=TODAY)
    assert db.tag_counts(conn) == []


def test_due_can_be_filtered_by_tag(conn):
    _add(conn, title="client due", review_on=TODAY, tags=["client"])
    _add(conn, title="hiring due", review_on=TODAY, tags=["hiring"])
    _add(conn, title="client later", review_on=TODAY + timedelta(days=9), tags=["client"])

    due = db.due_decisions(conn, TODAY, tag="Client")
    assert [d.title for d in due] == ["client due"]


def test_get_missing_decision_returns_none(conn):
    assert db.get_decision(conn, 7) is None


def test_newer_schema_is_refused(tmp_path):
    path = tmp_path / "journal.db"
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA user_version = 5")
    raw.commit()
    raw.close()
    with pytest.raises(JournalError, match="newer version"):
        db.connect(path)


def test_non_database_file_is_reported_as_sqlite_error(tmp_path):
    path = tmp_path / "journal.db"
    path.write_bytes(b"this is not a sqlite file at all, just text" * 10)
    with pytest.raises(sqlite3.DatabaseError):
        db.connect(path)


def test_reopening_keeps_data(tmp_path):
    path = tmp_path / "journal.db"
    first = db.connect(path)
    _add(first)
    first.close()
    second = db.connect(path)
    try:
        assert db.get_decision(second, 1).title == "Hire Sam"
        assert second.execute("PRAGMA user_version").fetchone()[0] == 4
    finally:
        second.close()


def test_path_type_is_accepted(tmp_path):
    conn = db.connect(Path(tmp_path) / "journal.db")
    conn.close()


# The schema exactly as version 0.1.0 wrote it, so the upgrade test uses a real old file.
V1_SCHEMA = """
CREATE TABLE decisions (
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


def _write_v1_journal(path):
    raw = sqlite3.connect(path)
    raw.execute(V1_SCHEMA)
    raw.executemany(
        "INSERT INTO decisions (title, reasoning, prediction, confidence, created_at, review_on, "
        "outcome, outcome_note, graded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("graded one", "because", "it works", 80, "2026-01-01T00:00:00+00:00", "2026-02-01",
             "right", "on time", "2026-02-01T10:00:00+00:00"),
            ("still open", None, "maybe", 60, "2026-01-02T00:00:00+00:00", "2026-02-02",
             None, None, None),
            ("graded two", None, "nope", 70, "2026-01-03T00:00:00+00:00", "2026-02-03",
             "wrong", None, "2026-02-03T10:00:00+00:00"),
        ],
    )
    raw.execute("PRAGMA user_version = 1")
    raw.commit()
    raw.close()


def test_v1_journal_is_upgraded_in_place_and_keeps_its_grades(tmp_path):
    path = tmp_path / "journal.db"
    _write_v1_journal(path)
    conn = db.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
        assert [(d.title, d.outcome, d.outcome_note) for d in db.list_decisions(conn)] == [
            ("graded one", "right", "on time"),
            ("still open", None, None),
            ("graded two", "wrong", None),
        ]
        history = conn.execute(
            "SELECT decision_id, outcome, outcome_note, graded_at FROM grade_history ORDER BY id"
        ).fetchall()
        assert [tuple(row) for row in history] == [
            (1, "right", "on time", "2026-02-01T10:00:00+00:00"),
            (3, "wrong", None, "2026-02-03T10:00:00+00:00"),
        ]
    finally:
        conn.close()


def test_reopening_an_upgraded_journal_does_not_copy_history_twice(tmp_path):
    path = tmp_path / "journal.db"
    _write_v1_journal(path)
    db.connect(path).close()
    conn = db.connect(path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM grade_history").fetchone()[0] == 2
    finally:
        conn.close()


# The decisions and grade_history tables exactly as version 0.6.0 (schema 2) wrote them.
V2_DECISIONS_DDL = """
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

V2_HISTORY_DDL = """
CREATE TABLE IF NOT EXISTS grade_history (
    id           INTEGER PRIMARY KEY,
    decision_id  INTEGER NOT NULL REFERENCES decisions(id),
    outcome      TEXT NOT NULL CHECK (outcome IN ('right', 'partly', 'wrong')),
    outcome_note TEXT,
    graded_at    TEXT NOT NULL
)
"""


def _write_v2_journal(path):
    raw = sqlite3.connect(path)
    raw.execute(V2_DECISIONS_DDL)
    raw.execute(V2_HISTORY_DDL)
    raw.execute(
        "INSERT INTO decisions (title, reasoning, prediction, confidence, created_at, review_on, "
        "outcome, outcome_note, graded_at) VALUES "
        "('Hire Sam', NULL, 'offer accepted', 70, '2026-12-01T09:00:00+00:00', '2026-12-20', "
        "'right', 'signed', '2026-12-21T09:00:00+00:00')"
    )
    raw.execute(
        "INSERT INTO grade_history (decision_id, outcome, outcome_note, graded_at) VALUES "
        "(1, 'right', 'signed', '2026-12-21T09:00:00+00:00')"
    )
    raw.execute("PRAGMA user_version = 2")
    raw.commit()
    raw.close()


def test_v2_journal_is_upgraded_in_place_and_takes_tags(tmp_path):
    path = tmp_path / "journal.db"
    _write_v2_journal(path)
    conn = db.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
        decision = db.get_decision(conn, 1)
        assert (decision.title, decision.outcome) == ("Hire Sam", "right")
        assert [event.outcome for event in db.grade_history(conn, 1)] == ["right"]
        db.set_tags(conn, 1, ["client"])
        assert db.tags_by_id(conn) == {1: ("client",)}
    finally:
        conn.close()


# The decisions, grade_history and decision_tags tables exactly as version 0.7.0 (schema 3) wrote them.
V3_TAGS_DDL = """
CREATE TABLE IF NOT EXISTS decision_tags (
    decision_id  INTEGER NOT NULL REFERENCES decisions(id),
    tag          TEXT NOT NULL,
    PRIMARY KEY (decision_id, tag)
)
"""


def _write_v3_journal(path):
    raw = sqlite3.connect(path)
    raw.execute(V2_DECISIONS_DDL)
    raw.execute(V2_HISTORY_DDL)
    raw.execute(V3_TAGS_DDL)
    raw.execute(
        "INSERT INTO decisions (title, reasoning, prediction, confidence, created_at, review_on) "
        "VALUES ('Hire Sam', NULL, 'offer accepted', 70, '2026-12-01T09:00:00+00:00', '2026-12-20')"
    )
    raw.execute("INSERT INTO decision_tags (decision_id, tag) VALUES (1, 'client')")
    raw.execute("PRAGMA user_version = 3")
    raw.commit()
    raw.close()


def test_v3_journal_is_upgraded_to_schema_4_and_keeps_its_tags(tmp_path):
    path = tmp_path / "journal.db"
    _write_v3_journal(path)
    conn = db.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
        assert db.tags_by_id(conn) == {1: ("client",)}
        # Changes made before the upgrade were never recorded, so the history starts empty.
        assert db.tag_history(conn, 1) == []
        assert [row[1] for row in conn.execute("PRAGMA table_info(tag_history)")] == [
            "id",
            "decision_id",
            "tag",
            "action",
            "changed_at",
        ]
    finally:
        conn.close()


def test_a_new_journal_has_the_tags_table(tmp_path):
    conn = db.connect(tmp_path / "journal.db")
    try:
        assert [row[1] for row in conn.execute("PRAGMA table_info(decision_tags)")] == [
            "decision_id",
            "tag",
        ]
    finally:
        conn.close()


def test_tags_are_trimmed_case_folded_and_kept_once(conn):
    decision_id = _add(conn, tags=["  Client ", "client", "Hiring"])
    assert db.tags_by_id(conn)[decision_id] == ("client", "hiring")


@pytest.mark.parametrize("tag", ["", "   ", "x" * 41])
def test_a_bad_tag_is_refused_and_records_nothing(conn, tag):
    with pytest.raises(JournalError, match="tag"):
        _add(conn, tags=[tag])
    assert db.list_decisions(conn) == []


def test_a_tag_of_40_characters_is_allowed(conn):
    decision_id = _add(conn, tags=["x" * 40])
    assert db.tags_by_id(conn)[decision_id] == ("x" * 40,)


def test_set_tags_replaces_the_whole_set_and_an_empty_list_clears_it(conn):
    decision_id = _add(conn, tags=["client"])
    db.set_tags(conn, decision_id, ["ops", "Vendor"])
    assert db.tags_by_id(conn)[decision_id] == ("ops", "vendor")
    db.set_tags(conn, decision_id, [])
    assert decision_id not in db.tags_by_id(conn)


def test_set_tags_refuses_a_deleted_or_missing_decision(conn):
    decision_id = _add(conn)
    db.delete_decision(conn, decision_id, now=NOW)
    with pytest.raises(JournalError, match="no decision with id"):
        db.set_tags(conn, decision_id, ["client"])
    with pytest.raises(JournalError, match="no decision with id"):
        db.set_tags(conn, 99, ["client"])


def test_tags_stay_through_delete_and_restore(conn):
    decision_id = _add(conn, tags=["client"])
    db.delete_decision(conn, decision_id, now=NOW)
    assert db.tags_by_id(conn)[decision_id] == ("client",)
    db.restore_decision(conn, decision_id)
    assert db.tags_by_id(conn)[decision_id] == ("client",)


def test_tag_changes_are_recorded_in_order(conn):
    decision_id = _add(conn, tags=["ops"])
    db.set_tags(conn, decision_id, ["ops", "vendor"], now=NOW + timedelta(hours=1))
    db.set_tags(conn, decision_id, ["vendor"], now=NOW + timedelta(hours=2))
    events = db.tag_history(conn, decision_id)
    assert [(event.tag, event.action) for event in events] == [
        ("ops", "added"),
        ("vendor", "added"),
        ("ops", "removed"),
    ]
    assert [event.changed_at for event in events] == [
        "2026-12-24T09:30:00+00:00",
        "2026-12-24T10:30:00+00:00",
        "2026-12-24T11:30:00+00:00",
    ]


def test_a_tag_change_that_changes_nothing_records_nothing(conn):
    decision_id = _add(conn, tags=["ops"])
    db.set_tags(conn, decision_id, ["OPS "], now=NOW + timedelta(hours=1))
    assert [event.action for event in db.tag_history(conn, decision_id)] == ["added"]


def test_tag_history_stays_through_delete_and_restore(conn):
    decision_id = _add(conn, tags=["ops"])
    db.set_tags(conn, decision_id, [], now=NOW + timedelta(hours=1))
    db.delete_decision(conn, decision_id, now=NOW)
    db.restore_decision(conn, decision_id)
    assert [(event.tag, event.action) for event in db.tag_history(conn, decision_id)] == [
        ("ops", "added"),
        ("ops", "removed"),
    ]


def test_list_by_tag_ignores_case_and_leaves_out_deleted(conn):
    _add(conn, title="Hire Sam", tags=["client"])
    deleted = _add(conn, title="Hire Pat", tags=["Client"])
    _add(conn, title="Move office", tags=["ops"])
    db.delete_decision(conn, deleted, now=NOW)
    assert [d.title for d in db.list_decisions(conn, "all", tag="CLIENT")] == ["Hire Sam"]
    assert [d.title for d in db.list_decisions(conn, "all", tag="ops")] == ["Move office"]


def test_rename_tag_moves_the_tag_on_live_and_deleted_decisions(conn):
    live = _add(conn, title="Hire Sam", tags=["clinet"])
    gone = _add(conn, title="Hire Pat", tags=["clinet"])
    db.delete_decision(conn, gone, now=NOW)
    renamed = db.rename_tag(conn, "clinet", "client", now=NOW + timedelta(hours=1))
    assert (renamed.decisions, renamed.deleted) == (2, 1)
    assert db.tags_by_id(conn)[live] == ("client",)
    assert db.tags_by_id(conn)[gone] == ("client",)


def test_rename_tag_records_the_removal_and_the_addition_in_history(conn):
    decision_id = _add(conn, tags=["clinet"])
    db.rename_tag(conn, "clinet", "client", now=NOW + timedelta(hours=1))
    events = db.tag_history(conn, decision_id)
    assert [(event.tag, event.action) for event in events] == [
        ("clinet", "added"),
        ("clinet", "removed"),
        ("client", "added"),
    ]
    assert [event.changed_at for event in events[1:]] == ["2026-12-24T10:30:00+00:00"] * 2


def test_rename_tag_onto_a_tag_the_decision_has_keeps_one_copy(conn):
    decision_id = _add(conn, tags=["clinet", "client"])
    assert db.rename_tag(conn, "clinet", "client", now=NOW + timedelta(hours=1)).decisions == 1
    assert db.tags_by_id(conn)[decision_id] == ("client",)
    history = db.tag_history(conn, decision_id)
    assert len(history) == 3
    assert (history[2].tag, history[2].action) == ("clinet", "removed")


def test_rename_tag_ignores_case_and_spacing_in_both_names(conn):
    decision_id = _add(conn, tags=["clinet"])
    assert db.rename_tag(conn, " CLINET ", "  Client ", now=NOW + timedelta(hours=1)).decisions == 1
    assert db.tags_by_id(conn)[decision_id] == ("client",)


def test_rename_tag_refuses_a_tag_no_decision_carries(conn):
    decision_id = _add(conn, tags=["ops"])
    with pytest.raises(JournalError, match="no decision has the tag"):
        db.rename_tag(conn, "clinet", "client", now=NOW + timedelta(hours=1))
    assert db.tags_by_id(conn)[decision_id] == ("ops",)


def test_rename_tag_refuses_the_same_name(conn):
    _add(conn, tags=["client"])
    with pytest.raises(JournalError, match="same"):
        db.rename_tag(conn, "Client", "client", now=NOW + timedelta(hours=1))


def test_rename_tag_refuses_a_bad_new_name_before_any_write(conn):
    decision_id = _add(conn, tags=["ops"])
    with pytest.raises(JournalError, match="tag"):
        db.rename_tag(conn, "ops", "x" * 41, now=NOW + timedelta(hours=1))
    assert db.tags_by_id(conn)[decision_id] == ("ops",)
    assert len(db.tag_history(conn, decision_id)) == 1


def test_failed_upgrade_leaves_the_file_at_version_1(tmp_path):
    path = tmp_path / "journal.db"
    _write_v1_journal(path)
    raw = sqlite3.connect(path)
    raw.execute("ALTER TABLE decisions ADD COLUMN deleted_at TEXT")
    raw.commit()
    raw.close()
    with pytest.raises(sqlite3.OperationalError):
        db.connect(path)
    raw = sqlite3.connect(path)
    try:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 1
        assert raw.execute("SELECT name FROM sqlite_master WHERE name = 'grade_history'").fetchone() is None
    finally:
        raw.close()


def test_edit_changes_the_words_and_review_date(conn):
    _add(conn, title="Hire Sam", prediction="offer accepted", confidence=72)
    edited = db.edit_decision(
        conn,
        1,
        title="  Hire  Sam  Lee ",
        prediction="offer accepted by Friday",
        reasoning="  good fit  ",
        review_on=date(2027, 1, 15),
    )
    assert edited.title == "Hire Sam Lee"
    assert edited.prediction == "offer accepted by Friday"
    assert edited.reasoning == "good fit"
    assert edited.review_on == "2027-01-15"
    assert edited.confidence == 72
    assert edited.created_at == "2026-12-24T09:30:00+00:00"


def test_edit_never_changes_confidence_or_the_grade(conn):
    _add(conn, confidence=72)
    db.grade_decision(conn, 1, "partly", note="close", now=NOW)
    edited = db.edit_decision(conn, 1, title="Renamed")
    assert edited.confidence == 72
    assert (edited.outcome, edited.outcome_note, edited.graded_at) == (
        "partly",
        "close",
        "2026-12-24T09:30:00+00:00",
    )


def test_edit_with_empty_reasoning_clears_it(conn):
    _add(conn, reasoning="old reason")
    assert db.edit_decision(conn, 1, reasoning="   ").reasoning is None


def test_edit_refuses_an_empty_title_and_nothing_to_change(conn):
    _add(conn)
    with pytest.raises(JournalError, match="title cannot be empty"):
        db.edit_decision(conn, 1, title="  ")
    with pytest.raises(JournalError, match="nothing to change"):
        db.edit_decision(conn, 1)


def test_edit_unknown_id_is_refused(conn):
    with pytest.raises(JournalError, match="no decision with id 9"):
        db.edit_decision(conn, 9, title="x")


def test_delete_hides_the_decision_but_keeps_the_row(conn):
    _add(conn, title="keep")
    _add(conn, title="gone", review_on=TODAY - timedelta(days=1))
    deleted = db.delete_decision(conn, 2, now=NOW)
    assert deleted.title == "gone"
    assert [d.title for d in db.list_decisions(conn)] == ["keep"]
    assert db.get_decision(conn, 2) is None
    assert db.due_decisions(conn, TODAY) == []
    assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 2
    assert conn.execute("SELECT deleted_at FROM decisions WHERE id = 2").fetchone()[0] == (
        "2026-12-24T09:30:00+00:00"
    )


def test_deleted_graded_decision_leaves_the_graded_list(conn):
    _add(conn)
    db.grade_decision(conn, 1, "right", now=NOW)
    db.delete_decision(conn, 1, now=NOW)
    assert db.list_decisions(conn, "graded") == []


def test_deleting_twice_or_an_unknown_id_is_refused(conn):
    _add(conn)
    db.delete_decision(conn, 1, now=NOW)
    with pytest.raises(JournalError, match="no decision with id 1"):
        db.delete_decision(conn, 1, now=NOW)
    with pytest.raises(JournalError, match="no decision with id 8"):
        db.delete_decision(conn, 8, now=NOW)


def test_deleted_decisions_cannot_be_graded_or_edited(conn):
    _add(conn)
    db.delete_decision(conn, 1, now=NOW)
    with pytest.raises(JournalError, match="no decision with id 1"):
        db.grade_decision(conn, 1, "right", now=NOW)
    with pytest.raises(JournalError, match="no decision with id 1"):
        db.edit_decision(conn, 1, title="x")
    assert conn.execute("SELECT COUNT(*) FROM grade_history").fetchone()[0] == 0


def test_dump_decisions_includes_deleted_ones_with_their_deleted_at(conn):
    live = _add(conn, title="live", review_on=TODAY)
    gone = _add(conn, title="gone", review_on=TODAY)
    db.delete_decision(conn, gone, now=NOW)

    rows = db.dump_decisions(conn)
    assert [(decision.id, deleted_at is None) for decision, deleted_at in rows] == [
        (live, True),
        (gone, False),
    ]
    assert rows[1][0].title == "gone"


def test_restore_brings_the_decision_back_with_its_grades(conn):
    _add(conn, title="back")
    db.grade_decision(conn, 1, "right", now=NOW)
    db.delete_decision(conn, 1, now=NOW)
    restored = db.restore_decision(conn, 1)
    assert restored.title == "back"
    assert [d.title for d in db.list_decisions(conn)] == ["back"]
    assert db.get_decision(conn, 1).outcome == "right"
    assert conn.execute("SELECT deleted_at FROM decisions WHERE id = 1").fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM grade_history").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1


def test_a_restored_decision_can_be_deleted_and_restored_again(conn):
    _add(conn)
    db.delete_decision(conn, 1, now=NOW)
    db.restore_decision(conn, 1)
    db.delete_decision(conn, 1, now=NOW)
    assert db.list_decisions(conn) == []
    db.restore_decision(conn, 1)
    assert [d.id for d in db.list_decisions(conn)] == [1]


def test_restoring_a_live_decision_is_refused(conn):
    _add(conn)
    with pytest.raises(JournalError, match="decision 1 is not deleted"):
        db.restore_decision(conn, 1)


def test_restoring_an_unknown_id_is_refused(conn):
    with pytest.raises(JournalError, match="no deleted decision with id 8"):
        db.restore_decision(conn, 8)
