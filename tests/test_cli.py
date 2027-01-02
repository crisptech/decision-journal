import csv
import io
import json
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from journal import __version__, db
from journal.cli import main

TODAY = date(2026, 12, 24)
NOW = datetime(2026, 12, 24, 9, 30, tzinfo=timezone.utc)
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# The six decisions from test_stats.py, plus four right at 80%.
SIX_PLUS_FOUR = [
    (70, "right"),
    (72, "wrong"),
    (74, "wrong"),
    (76, "partly"),
    (78, "wrong"),
    (90, "right"),
    (80, "right"),
    (80, "right"),
    (80, "right"),
    (80, "right"),
]


def run(capsys, *argv):
    code = main(list(argv), today=TODAY)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def run_at(capsys, today, utc_today, *argv):
    """Run a command with the local day and the UTC day pinned separately."""
    code = main(list(argv), today=today, utc_today=utc_today)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def seed(conn, pairs, review_on=TODAY):
    """Add and grade decisions directly; returns their ids."""
    ids = []
    for index, (confidence, outcome) in enumerate(pairs):
        decision_id = db.add_decision(
            conn,
            title=f"decision {index}",
            prediction="it happens",
            confidence=confidence,
            review_on=review_on,
            now=NOW,
        )
        db.grade_decision(conn, decision_id, outcome, now=NOW)
        ids.append(decision_id)
    return ids


def test_add_uses_a_90_day_review_by_default(capsys):
    code, out, err = run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70")
    assert code == 0
    assert err == ""
    assert "Recorded decision 1: Hire Sam" in out
    assert "Confidence 70%. Review on 2027-03-24." in out


def test_add_with_review_in_days(capsys):
    code, out, _ = run(
        capsys, "add", "Switch vendor", "--expect", "costs drop", "--confidence", "60", "--review-in", "30d"
    )
    assert code == 0
    assert "Review on 2027-01-23." in out


def test_add_with_review_on_date_and_reasoning(capsys, conn):
    code, out, _ = run(
        capsys,
        "add",
        "Ship 0.1",
        "--expect",
        "no rollback",
        "--confidence",
        "85",
        "--review-on",
        "2027-03-01",
        "--reasoning",
        "tests are green",
    )
    assert code == 0
    assert "Review on 2027-03-01." in out
    assert db.get_decision(conn, 1).reasoning == "tests are green"


def test_add_refuses_confidence_below_50_with_a_short_reason(capsys, conn):
    code, out, err = run(capsys, "add", "Flip", "--expect", "x", "--confidence", "45")
    assert code == 2
    assert "confidence 45 is outside 50 to 99" in err
    assert "flip the claim" in err
    assert db.list_decisions(conn) == []


def test_add_refuses_confidence_of_100(capsys):
    code, _, err = run(capsys, "add", "Certain", "--expect", "x", "--confidence", "100")
    assert code == 2
    assert "outside 50 to 99" in err


@pytest.mark.parametrize("value", ["50", "99"])
def test_add_accepts_the_confidence_bounds(capsys, value):
    code, _, _ = run(capsys, "add", "Bound", "--expect", "x", "--confidence", value)
    assert code == 0


def test_add_refuses_non_integer_confidence(capsys):
    code, _, err = run(capsys, "add", "Half", "--expect", "x", "--confidence", "70.5")
    assert code == 2
    assert "whole number" in err


def test_add_refuses_both_review_options(capsys):
    code, _, err = run(
        capsys, "add", "Both", "--expect", "x", "--confidence", "70", "--review-in", "9d", "--review-on", "2027-01-01"
    )
    assert code == 2
    assert "not allowed with argument" in err


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--review-in", "0d"], "between 1d and 36500d"),
        (["--review-in", "90"], "such as 90d"),
        (["--review-on", "2026-12-01"], "in the past"),
        (["--review-on", "2027-02-30"], "not a real calendar date"),
    ],
)
def test_add_refuses_bad_review_dates(capsys, conn, extra, message):
    code, _, err = run(capsys, "add", "Date", "--expect", "x", "--confidence", "70", *extra)
    assert code == 1
    assert message in err
    assert db.list_decisions(conn) == []


def test_add_requires_expect_and_confidence(capsys):
    code, _, err = run(capsys, "add", "No expectation", "--confidence", "70")
    assert code == 2
    assert "--expect" in err


def test_titles_with_unicode_are_listed(capsys, conn):
    run(capsys, "add", "Café move", "--expect", "x", "--confidence", "60")
    code, out, _ = run(capsys, "list")
    assert code == 0
    assert "Café move" in out


def test_grade_then_list_filters(capsys, conn):
    seed_titles = ["alpha", "beta", "gamma"]
    for title in seed_titles:
        db.add_decision(conn, title=title, prediction="x", confidence=70, review_on=TODAY, now=NOW)

    code, out, _ = run(capsys, "grade", "2", "right", "--note", "it held")
    assert code == 0
    assert "Graded decision 2 as right: beta" in out

    _, out_open, _ = run(capsys, "list", "--open")
    assert "alpha" in out_open and "gamma" in out_open and "beta" not in out_open

    _, out_graded, _ = run(capsys, "list", "--graded")
    assert "beta" in out_graded and "alpha" not in out_graded

    _, out_all, _ = run(capsys, "list")
    assert all(title in out_all for title in seed_titles)


def test_grading_again_changes_the_grade_and_show_keeps_the_history(capsys, conn):
    db.add_decision(conn, title="once", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    run(capsys, "grade", "1", "right", "--note", "first read")
    code, out, err = run(capsys, "grade", "1", "wrong", "--note", "second read")
    assert code == 0
    assert err == ""
    assert "Changed decision 1 from right to wrong: once" in out

    code, out, _ = run(capsys, "show", "1")
    assert code == 0
    assert "Grade history:" in out
    assert "right  first read" in out
    assert "wrong  second read" in out


def test_stats_use_the_latest_grade_after_a_regrade(capsys, conn):
    ids = seed(conn, [(80, "right")] * 10)
    db.grade_decision(conn, ids[-1], "wrong", now=NOW)
    code, out, _ = run(capsys, "stats", "--json")
    assert code == 0
    data = json.loads(out)
    eighties = next(bucket for bucket in data["buckets"] if bucket["range"] == "80-89")
    assert eighties["n"] == 10
    # Nine rights and one wrong at 80%: hit rate 90.0, Brier (9 * 0.04 + 0.64) / 10 = 0.1.
    assert eighties["hit_rate"] == 90.0
    assert data["brier_score"] == pytest.approx(0.1, abs=1e-12)


def test_deleted_graded_decisions_leave_the_calibration(capsys, conn):
    ids = seed(conn, [(70, "right")] * 10)
    code, _, err = run(capsys, "delete", str(ids[0]))
    assert code == 0
    assert err == ""
    code, out, _ = run(capsys, "stats")
    assert "Graded decisions: 9" in out
    assert "Grade at least 10 decisions to see calibration." in out


def test_delete_hides_a_decision_from_every_view_but_keeps_the_row(capsys, conn):
    db.add_decision(conn, title="keep me", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    db.add_decision(conn, title="remove me", prediction="x", confidence=60, review_on=TODAY, now=NOW)
    code, out, err = run(capsys, "delete", "2")
    assert code == 0
    assert err == ""
    assert "Deleted decision 2: remove me" in out

    _, listed, _ = run(capsys, "list")
    _, due, _ = run(capsys, "due")
    _, exported, _ = run(capsys, "export")
    assert "keep me" in listed and "remove me" not in listed
    assert "keep me" in due and "remove me" not in due
    assert "keep me" in exported and "remove me" not in exported
    assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 2


def test_list_deleted_shows_only_the_hidden_decisions(capsys, conn):
    db.add_decision(conn, title="keep me", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    db.add_decision(conn, title="remove me", prediction="x", confidence=60, review_on=TODAY, now=NOW)
    run(capsys, "delete", "2")
    code, out, err = run(capsys, "list", "--deleted")
    assert code == 0
    assert err == ""
    assert "remove me" in out and "keep me" not in out


def test_list_deleted_with_nothing_deleted_says_so(capsys, conn):
    db.add_decision(conn, title="keep me", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    code, out, _ = run(capsys, "list", "--deleted")
    assert code == 0
    assert "No deleted decisions." in out


def test_delete_unknown_id_is_refused(capsys):
    code, _, err = run(capsys, "delete", "77")
    assert code == 1
    assert "no decision with id 77" in err


def test_restore_brings_a_deleted_decision_back(capsys, conn):
    db.add_decision(conn, title="come back", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    run(capsys, "delete", "1")
    code, out, err = run(capsys, "restore", "1")
    assert (code, err) == (0, "")
    assert "Restored decision 1: come back" in out
    _, listed, _ = run(capsys, "list")
    assert "come back" in listed


def test_delete_prints_the_command_that_restores(capsys, conn):
    db.add_decision(conn, title="x", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    _, out, _ = run(capsys, "delete", "1")
    assert "Restore it with: journal restore 1" in out


def test_restore_refuses_a_live_decision(capsys, conn):
    db.add_decision(conn, title="x", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    code, _, err = run(capsys, "restore", "1")
    assert code == 1
    assert "decision 1 is not deleted" in err


def test_restore_refuses_an_unknown_id(capsys):
    code, _, err = run(capsys, "restore", "77")
    assert code == 1
    assert "no deleted decision with id 77" in err


def test_restored_graded_decision_counts_in_stats_again(capsys, conn):
    ids = seed(conn, [(70, "right")] * 10)
    run(capsys, "delete", str(ids[0]))
    _, out, _ = run(capsys, "stats")
    assert "Graded decisions: 9" in out
    run(capsys, "restore", str(ids[0]))
    _, out, _ = run(capsys, "stats")
    assert "Graded decisions: 10" in out
    assert "Grade at least 10 decisions" not in out


def test_help_lists_restore(capsys):
    code, out, _ = run(capsys, "--help")
    assert code == 0
    assert "restore" in out


def test_due_quiet_prints_nothing_and_signals_through_the_exit_code(capsys, conn):
    assert run(capsys, "due", "--quiet") == (0, "", "")
    db.add_decision(conn, title="due", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    assert run(capsys, "due", "--quiet") == (1, "", "")


def test_edit_changes_words_and_review_date_from_the_command_line(capsys, conn):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70")
    code, out, err = run(capsys, "edit", "1", "--title", "Hire Sam Lee", "--review-in", "30d")
    assert code == 0
    assert err == ""
    assert "Updated decision 1: Hire Sam Lee" in out
    assert "Review on 2027-01-23." in out
    edited = db.get_decision(conn, 1)
    assert (edited.title, edited.confidence, edited.review_on) == ("Hire Sam Lee", 70, "2027-01-23")


def test_edit_refuses_confidence_and_an_empty_change(capsys, conn):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70")
    code, _, err = run(capsys, "edit", "1", "--confidence", "90")
    assert code == 2
    assert "unrecognized arguments" in err
    code, _, err = run(capsys, "edit", "1")
    assert code == 1
    assert "nothing to change" in err
    assert db.get_decision(conn, 1).confidence == 70


def test_add_with_tags_shows_them_in_show_and_show_json(capsys, conn):
    code, _, err = run(
        capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70",
        "--tag", "Client", "--tag", "hiring",
    )
    assert code == 0 and err == ""
    _, shown, _ = run(capsys, "show", "1")
    assert "Tags" in shown and "client, hiring" in shown
    _, js, _ = run(capsys, "show", "1", "--json")
    assert json.loads(js)["tags"] == ["client", "hiring"]


def test_add_refuses_a_blank_tag_and_records_nothing(capsys, conn):
    code, out, err = run(
        capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70", "--tag", "  "
    )
    assert code == 1
    assert out == ""
    assert "tag cannot be empty" in err
    assert db.list_decisions(conn) == []


def test_edit_tag_replaces_the_set_and_clear_tags_removes_it(capsys, conn):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70", "--tag", "client")
    code, _, err = run(capsys, "edit", "1", "--tag", "ops", "--tag", "vendor")
    assert code == 0 and err == ""
    _, js, _ = run(capsys, "show", "1", "--json")
    assert json.loads(js)["tags"] == ["ops", "vendor"]
    code, _, _ = run(capsys, "edit", "1", "--clear-tags")
    assert code == 0
    _, js, _ = run(capsys, "show", "1", "--json")
    assert json.loads(js)["tags"] == []
    assert db.get_decision(conn, 1).title == "Hire Sam"


def test_clear_tags_and_tag_together_are_refused(capsys, conn):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70")
    code, out, err = run(capsys, "edit", "1", "--clear-tags", "--tag", "ops")
    assert code == 2 and out == ""
    assert "not allowed with argument" in err


def test_edit_refuses_a_bad_tag_before_changing_any_words(capsys, conn):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70")
    code, _, err = run(capsys, "edit", "1", "--title", "Hire Pat", "--tag", "  ")
    assert code == 1
    assert "tag cannot be empty" in err
    assert db.get_decision(conn, 1).title == "Hire Sam"


def test_list_tag_filters_and_combines_with_the_state(capsys, conn):
    db.add_decision(conn, title="Hire Sam", prediction="x", confidence=70, review_on=TODAY, tags=["client"], now=NOW)
    graded = db.add_decision(conn, title="Hire Pat", prediction="x", confidence=70, review_on=TODAY, tags=["Client"], now=NOW)
    db.grade_decision(conn, graded, "right", now=NOW)
    db.add_decision(conn, title="Move office", prediction="x", confidence=70, review_on=TODAY, tags=["ops"], now=NOW)
    code, out, err = run(capsys, "list", "--tag", "CLIENT")
    assert code == 0 and err == ""
    assert "Hire Sam" in out and "Hire Pat" in out and "Move office" not in out
    _, only_graded, _ = run(capsys, "list", "--tag", "client", "--graded")
    assert "Hire Pat" in only_graded and "Hire Sam" not in only_graded


def test_list_tag_with_nothing_tagged_says_so(capsys, conn):
    seed(conn, [(70, "right")])
    code, out, _ = run(capsys, "list", "--tag", "ops")
    assert code == 0
    assert out.strip() == 'No decisions tagged "ops".'


def test_list_tag_refuses_a_blank_tag(capsys, conn):
    code, out, err = run(capsys, "list", "--tag", "  ")
    assert code == 1 and out == ""
    assert "tag cannot be empty" in err


def test_list_json_has_a_tags_array_on_every_decision(capsys, conn):
    db.add_decision(conn, title="Hire Sam", prediction="x", confidence=70, review_on=TODAY, tags=["client"], now=NOW)
    db.add_decision(conn, title="Move office", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    _, js, _ = run(capsys, "list", "--json")
    assert [row["tags"] for row in json.loads(js)] == [["client"], []]


def test_export_writes_every_field_as_csv(capsys, conn):
    run(capsys, "add", "Hire Sam", "--expect", "offer, accepted", "--confidence", "70", "--reasoning", 'said "yes"')
    code, out, err = run(capsys, "export")
    assert code == 0
    assert err == ""
    rows = list(csv.reader(io.StringIO(out)))
    assert rows[0] == [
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
        "tags",
    ]
    assert rows[1][:5] == ["1", "Hire Sam", 'said "yes"', "offer, accepted", "70"]
    assert rows[1][7:] == ["", "", "", ""]


def test_export_has_a_tags_column_at_the_end_and_guards_formulas(capsys, conn):
    db.add_decision(conn, title="Hire Sam", prediction="x", confidence=70, review_on=TODAY, tags=["client", "hiring"], now=NOW)
    db.add_decision(conn, title="Move office", prediction="x", confidence=70, review_on=TODAY, tags=["=cmd"], now=NOW)
    db.add_decision(conn, title="Plain", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    code, out, _ = run(capsys, "export")
    assert code == 0
    rows = list(csv.reader(io.StringIO(out)))
    assert rows[0][-1] == "tags"
    assert [row[-1] for row in rows[1:]] == ["client; hiring", "'=cmd", ""]


def test_export_open_writes_only_ungraded_decisions(capsys, conn):
    db.add_decision(conn, title="still open", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    seed(conn, [(80, "right")])
    code, out, err = run(capsys, "export", "--open")
    assert code == 0
    assert err == ""
    assert [row["title"] for row in csv.DictReader(io.StringIO(out))] == ["still open"]


def test_export_graded_writes_only_graded_decisions(capsys, conn):
    db.add_decision(conn, title="still open", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    seed(conn, [(80, "right")])
    code, out, _ = run(capsys, "export", "--graded")
    assert code == 0
    assert [row["title"] for row in csv.DictReader(io.StringIO(out))] == ["decision 0"]
    _, everything, _ = run(capsys, "export")
    assert len(list(csv.DictReader(io.StringIO(everything)))) == 2


def test_export_open_and_graded_together_are_refused(capsys, conn):
    code, out, err = run(capsys, "export", "--open", "--graded")
    assert code == 2
    assert out == ""
    assert "not allowed with argument" in err


def test_export_shows_the_latest_grade(capsys, conn):
    db.add_decision(conn, title="graded twice", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    run(capsys, "grade", "1", "right")
    run(capsys, "grade", "1", "partly", "--note", "closer look")
    _, out, _ = run(capsys, "export")
    row = next(csv.DictReader(io.StringIO(out)))
    assert row["outcome"] == "partly"
    assert row["outcome_note"] == "closer look"


def test_export_to_a_file_refuses_to_overwrite_without_force(capsys, conn, tmp_path):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70")
    target = tmp_path / "decisions.csv"
    code, out, _ = run(capsys, "export", "--out", str(target))
    assert code == 0
    assert "Exported 1 decision to" in out
    assert target.read_text(encoding="utf-8").startswith("id,title,")

    code, _, err = run(capsys, "export", "--out", str(target))
    assert code == 1
    assert "already exists; use --force" in err

    code, out, _ = run(capsys, "export", "--out", str(target), "--force")
    assert code == 0
    assert "Exported 1 decision to" in out


def test_grade_unknown_id_is_refused(capsys):
    code, _, err = run(capsys, "grade", "99", "right")
    assert code == 1
    assert "no decision with id 99" in err


def test_grade_rejects_unknown_outcome_word(capsys, conn):
    db.add_decision(conn, title="word", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    code, _, err = run(capsys, "grade", "1", "maybe")
    assert code == 2
    assert "invalid choice" in err


def test_list_json_is_an_array_of_decisions(capsys, conn):
    db.add_decision(conn, title="open one", prediction="x", confidence=65, review_on=TODAY, now=NOW)
    seed(conn, [(80, "right")])
    code, out, _ = run(capsys, "list", "--json")
    assert code == 0
    rows = json.loads(out)
    assert [row["id"] for row in rows] == [1, 2]
    assert rows[0]["outcome"] is None and rows[0]["graded_at"] is None
    assert rows[1]["outcome"] == "right"
    assert set(rows[0]) == {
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
        "tags",
    }


def test_list_since_shows_decisions_created_in_the_window(capsys, conn):
    db.add_decision(conn, title="ancient choice", prediction="x", confidence=70, review_on=TODAY, now=NOW - timedelta(days=60))
    db.add_decision(conn, title="recent open", prediction="x", confidence=70, review_on=TODAY, now=NOW - timedelta(days=5))
    seed(conn, [(80, "right")])
    code, out, err = run(capsys, "list", "--since", "30d")
    assert code == 0
    assert err == ""
    assert "recent open" in out and "decision 0" in out
    assert "ancient" not in out
    _, js, _ = run(capsys, "list", "--since", "30d", "--json")
    assert [row["title"] for row in json.loads(js)] == ["recent open", "decision 0"]


def test_list_since_takes_a_date_and_combines_with_the_state_filter(capsys, conn):
    db.add_decision(conn, title="early open", prediction="x", confidence=70, review_on=TODAY, now=datetime(2026, 8, 20, tzinfo=timezone.utc))
    db.add_decision(conn, title="late open", prediction="x", confidence=70, review_on=TODAY, now=datetime(2026, 9, 5, tzinfo=timezone.utc))
    late = db.add_decision(conn, title="late graded", prediction="x", confidence=70, review_on=TODAY, now=datetime(2026, 9, 6, tzinfo=timezone.utc))
    db.grade_decision(conn, late, "right", now=NOW)

    _, both, _ = run(capsys, "list", "--since", "2026-09-01")
    assert "late open" in both and "late graded" in both
    assert "early open" not in both
    _, graded, _ = run(capsys, "list", "--since", "2026-09-01", "--graded")
    assert "late graded" in graded and "late open" not in graded
    _, opened, _ = run(capsys, "list", "--since", "2026-09-01", "--open")
    assert "late open" in opened and "late graded" not in opened


def test_list_since_limit_counts_only_decisions_in_the_window(capsys, conn):
    db.add_decision(conn, title="ancient choice", prediction="x", confidence=70, review_on=TODAY, now=NOW - timedelta(days=60))
    db.add_decision(conn, title="recent one", prediction="x", confidence=70, review_on=TODAY, now=NOW - timedelta(days=3))
    db.add_decision(conn, title="recent two", prediction="x", confidence=70, review_on=TODAY, now=NOW - timedelta(days=1))
    code, out, err = run(capsys, "list", "--since", "30d", "--limit", "1")
    assert code == 0
    assert "recent two" in out and "recent one" not in out and "ancient" not in out
    assert "of 2 decisions" in err


@pytest.mark.parametrize("window", ["0d", "later"])
def test_list_since_refuses_a_bad_window(capsys, conn, window):
    seed(conn, [(70, "right")])
    code, out, err = run(capsys, "list", "--since", window)
    assert code == 1
    assert out == ""
    assert "--since" in err


def test_list_since_with_nothing_in_the_window_says_so(capsys, conn):
    db.add_decision(conn, title="ancient choice", prediction="x", confidence=70, review_on=TODAY, now=NOW - timedelta(days=60))
    code, out, _ = run(capsys, "list", "--since", "30d")
    assert code == 0
    assert out.strip() == "No decisions created since 2026-11-24."


def test_list_until_shows_decisions_created_up_to_the_date(capsys, conn):
    db.add_decision(conn, title="early", prediction="x", confidence=70, review_on=TODAY, now=datetime(2026, 8, 20, tzinfo=timezone.utc))
    db.add_decision(conn, title="middle", prediction="x", confidence=70, review_on=TODAY, now=datetime(2026, 9, 5, tzinfo=timezone.utc))
    db.add_decision(conn, title="late", prediction="x", confidence=70, review_on=TODAY, now=datetime(2026, 10, 1, tzinfo=timezone.utc))
    code, out, err = run(capsys, "list", "--since", "2026-09-01", "--until", "2026-09-30")
    assert code == 0
    assert err == ""
    assert "middle" in out and "early" not in out and "late" not in out


def test_list_until_takes_days_ago_and_combines_with_the_state_filter(capsys, conn):
    db.add_decision(conn, title="old open", prediction="x", confidence=70, review_on=TODAY, now=NOW - timedelta(days=10))
    old_graded = db.add_decision(conn, title="old graded", prediction="x", confidence=70, review_on=TODAY, now=NOW - timedelta(days=9))
    db.grade_decision(conn, old_graded, "right", now=NOW)
    db.add_decision(conn, title="recent open", prediction="x", confidence=70, review_on=TODAY, now=NOW - timedelta(days=2))

    _, until_only, _ = run(capsys, "list", "--until", "7d")
    assert "old open" in until_only and "old graded" in until_only
    assert "recent open" not in until_only
    _, graded, _ = run(capsys, "list", "--until", "7d", "--graded")
    assert "old graded" in graded and "old open" not in graded


@pytest.mark.parametrize("window", ["0d", "later", "2099-01-01"])
def test_list_until_refuses_a_bad_window(capsys, conn, window):
    seed(conn, [(70, "right")])
    code, out, err = run(capsys, "list", "--until", window)
    assert code == 1
    assert out == ""
    assert "--until" in err


def test_list_since_later_than_until_is_refused(capsys, conn):
    seed(conn, [(70, "right")])
    code, out, err = run(capsys, "list", "--since", "2026-09-30", "--until", "2026-09-01")
    assert code == 1
    assert out == ""
    assert "--since" in err and "--until" in err


def test_window_today_is_the_utc_date_not_the_local_date(capsys, conn):
    # The local day is 2026-12-27, but UTC has already reached 2026-12-28.
    db.add_decision(conn, title="made late", prediction="x", confidence=70, review_on=TODAY, now=datetime(2026, 12, 26, 12, tzinfo=timezone.utc))
    code, out, err = run_at(capsys, date(2026, 12, 27), date(2026, 12, 28), "list", "--until", "2026-12-28")
    assert code == 0
    assert err == ""
    assert "made late" in out


def test_window_days_count_back_from_the_utc_date(capsys, conn):
    db.add_decision(conn, title="two days back", prediction="x", confidence=70, review_on=TODAY, now=datetime(2026, 12, 26, 12, tzinfo=timezone.utc))
    _, out, _ = run_at(capsys, date(2026, 12, 27), date(2026, 12, 28), "list", "--since", "1d")
    assert "two days back" not in out


def test_stats_since_counts_days_back_from_the_utc_date(capsys, conn):
    decision_id = db.add_decision(conn, title="graded then", prediction="x", confidence=70, review_on=TODAY, now=NOW - timedelta(days=30))
    db.grade_decision(conn, decision_id, "right", now=datetime(2026, 12, 26, 12, tzinfo=timezone.utc))
    _, out, _ = run_at(capsys, date(2026, 12, 27), date(2026, 12, 28), "stats", "--since", "1d")
    assert "Graded decisions: 0" in out


def test_list_when_empty(capsys):
    code, out, _ = run(capsys, "list")
    assert code == 0
    assert out.strip() == "No decisions yet. Record one with: journal add TITLE --expect TEXT --confidence N"


def test_find_prints_matching_decisions_oldest_first(capsys, conn):
    db.add_decision(conn, title="Sam, second", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    db.add_decision(conn, title="Move office", prediction="x", confidence=60, review_on=TODAY, now=NOW)
    db.add_decision(conn, title="Hire Sam", prediction="x", confidence=65, review_on=TODAY, now=NOW)
    code, out, err = run(capsys, "find", "sam")
    assert code == 0
    assert err == ""
    assert "Move office" not in out
    assert "CONFIDENCE" in out.splitlines()[0]
    assert out.index("Sam, second") < out.index("Hire Sam")


def test_find_json_is_an_array_of_matches(capsys, conn):
    db.add_decision(conn, title="Hire Sam", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    db.add_decision(conn, title="Move office", prediction="x", confidence=60, review_on=TODAY, now=NOW)
    code, out, _ = run(capsys, "find", "SAM", "--json")
    assert code == 0
    assert [row["title"] for row in json.loads(out)] == ["Hire Sam"]


def test_find_with_no_match_says_so_and_exits_1(capsys, conn):
    seed(conn, [(70, "right")])
    code, out, err = run(capsys, "find", "zebra")
    assert code == 1
    assert out == ""
    assert err.strip() == 'No decisions match "zebra".'


@pytest.mark.parametrize("text", ["", "   "])
def test_find_refuses_blank_text(capsys, conn, text):
    seed(conn, [(70, "right")])
    code, out, err = run(capsys, "find", text)
    assert code == 1
    assert out == ""
    assert "needs some text" in err


def test_find_matches_a_grade_note(capsys, conn):
    ids = seed(conn, [(70, "right")])
    db.grade_decision(conn, ids[0], "wrong", note="market dipped", now=NOW)
    code, out, err = run(capsys, "find", "dipped")
    assert code == 0
    assert err == ""
    assert "decision 0" in out


def test_find_matches_a_tag_name(capsys, conn):
    db.add_decision(conn, title="Hire Sam", prediction="x", confidence=70, review_on=TODAY, tags=["client"], now=NOW)
    db.add_decision(conn, title="Move office", prediction="x", confidence=60, review_on=TODAY, now=NOW)
    code, out, err = run(capsys, "find", "CLIENT")
    assert code == 0
    assert err == ""
    assert "Hire Sam" in out and "Move office" not in out


def test_find_skips_a_deleted_decision_whose_tag_matches(capsys, conn):
    decision_id = db.add_decision(conn, title="Hire Sam", prediction="x", confidence=70, review_on=TODAY, tags=["client"], now=NOW)
    db.delete_decision(conn, decision_id, now=NOW)
    code, out, err = run(capsys, "find", "client")
    assert code == 1
    assert out == ""


def test_show_json_includes_the_tag_history(capsys, conn):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70", "--tag", "client")
    run(capsys, "edit", "1", "--tag", "hiring")
    code, out, _ = run(capsys, "show", "1", "--json")
    assert code == 0
    history = json.loads(out)["tag_history"]
    assert [(row["tag"], row["action"]) for row in history] == [
        ("client", "added"),
        ("client", "removed"),
        ("hiring", "added"),
    ]
    assert set(history[0]) == {"tag", "action", "changed_at"}


def test_show_prints_every_field(capsys, conn):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70", "--reasoning", "good fit")
    code, out, _ = run(capsys, "show", "1")
    assert code == 0
    assert "Decision 1" in out
    assert "Title" in out and "Hire Sam" in out
    assert "Expected" in out and "offer accepted" in out
    assert "Reasoning" in out and "good fit" in out
    assert "70%" in out
    assert "not graded yet" in out


def test_show_unknown_id(capsys):
    code, _, err = run(capsys, "show", "5")
    assert code == 1
    assert "no decision with id 5" in err


def test_show_json_is_one_decision_with_its_grade_history(capsys, conn):
    ids = seed(conn, [(70, "right")])
    db.grade_decision(conn, ids[0], "partly", note="slow start", now=NOW)
    code, out, err = run(capsys, "show", "1", "--json")
    assert code == 0
    assert err == ""
    body = json.loads(out)
    assert body["id"] == 1 and body["title"] == "decision 0"
    assert body["outcome"] == "partly" and body["confidence"] == 70
    assert [event["outcome"] for event in body["grade_history"]] == ["right", "partly"]
    assert body["grade_history"][1]["outcome_note"] == "slow start"


def test_dump_has_every_decision_with_its_history(capsys, conn):
    kept = db.add_decision(
        conn, title="kept", prediction="it happens", confidence=70, review_on=TODAY, tags=["client"], now=NOW
    )
    db.grade_decision(conn, kept, "right", now=NOW)
    db.grade_decision(conn, kept, "partly", note="slow start", now=NOW)
    db.set_tags(conn, kept, ["client", "ops"], now=NOW)
    gone = db.add_decision(
        conn, title="gone", prediction="it happens", confidence=60, review_on=TODAY, tags=["archive"], now=NOW
    )
    db.delete_decision(conn, gone, now=NOW)

    code, out, err = run(capsys, "dump")
    assert code == 0
    assert err == ""
    body = json.loads(out)
    assert body["format"] == "decision-journal-dump"
    assert body["schema_version"] == db.SCHEMA_VERSION
    first, second = body["decisions"]
    assert (first["id"], second["id"]) == (kept, gone)
    assert first["outcome"] == "partly" and first["deleted_at"] is None
    assert first["tags"] == ["client", "ops"]
    assert [event["outcome"] for event in first["grade_history"]] == ["right", "partly"]
    assert first["grade_history"][1]["outcome_note"] == "slow start"
    assert sorted((event["tag"], event["action"]) for event in first["tag_history"]) == [
        ("client", "added"),
        ("ops", "added"),
    ]
    assert second["deleted_at"] is not None and second["tags"] == ["archive"]


def test_dump_of_an_empty_journal_has_no_decisions(capsys, conn):
    code, out, _ = run(capsys, "dump")
    assert code == 0
    assert json.loads(out) == {
        "format": "decision-journal-dump",
        "schema_version": db.SCHEMA_VERSION,
        "decisions": [],
    }


def test_dump_to_a_file_refuses_to_overwrite_without_force(capsys, conn, tmp_path):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70")
    target = tmp_path / "journal-dump.json"
    code, out, _ = run(capsys, "dump", "--out", str(target))
    assert code == 0
    assert "Dumped 1 decision to" in out
    assert json.loads(target.read_text(encoding="utf-8"))["decisions"][0]["title"] == "Hire Sam"

    code, _, err = run(capsys, "dump", "--out", str(target))
    assert code == 1
    assert "already exists; use --force" in err

    code, out, _ = run(capsys, "dump", "--out", str(target), "--force")
    assert code == 0
    assert "Dumped 1 decision to" in out


def test_show_json_unknown_id_is_refused(capsys):
    code, out, err = run(capsys, "show", "5", "--json")
    assert code == 1
    assert out == ""
    assert "no decision with id 5" in err


def test_due_lists_only_open_decisions_whose_day_has_come(capsys, conn):
    db.add_decision(conn, title="due today", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    db.add_decision(
        conn, title="due tomorrow", prediction="x", confidence=70, review_on=TODAY + timedelta(days=1), now=NOW
    )
    db.add_decision(conn, title="done already", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    db.grade_decision(conn, 3, "right", now=NOW)

    code, out, _ = run(capsys, "due")
    assert code == 0
    assert "due today" in out
    assert "due tomorrow" not in out
    assert "done already" not in out


def test_due_when_nothing_is_due(capsys):
    code, out, _ = run(capsys, "due")
    assert code == 0
    assert out.strip() == "Nothing is due for review."


def test_due_within_lists_the_due_and_the_upcoming(capsys, conn):
    db.add_decision(conn, title="due today", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    db.add_decision(
        conn, title="in three days", prediction="x", confidence=70,
        review_on=TODAY + timedelta(days=3), now=NOW,
    )
    db.add_decision(
        conn, title="in ten days", prediction="x", confidence=70,
        review_on=TODAY + timedelta(days=10), now=NOW,
    )
    code, out, err = run(capsys, "due", "--within", "7d")
    assert code == 0
    assert err == ""
    assert "Due or coming up by 2026-12-31:" in out
    assert "due today" in out
    assert "in three days" in out
    assert "in ten days" not in out


def test_due_within_quiet_exits_1_when_something_is_coming(capsys, conn):
    db.add_decision(
        conn, title="in three days", prediction="x", confidence=70,
        review_on=TODAY + timedelta(days=3), now=NOW,
    )
    code, out, _ = run(capsys, "due", "--within", "7d", "--quiet")
    assert code == 1
    assert out == ""
    code, out, _ = run(capsys, "due", "--quiet")
    assert code == 0
    assert out == ""


@pytest.mark.parametrize(("text", "message"), [("0d", "between 1d and 36500d"), ("later", "--within takes")])
def test_due_within_refuses_a_bad_window(capsys, conn, text, message):
    code, out, err = run(capsys, "due", "--within", text)
    assert code == 1
    assert out == ""
    assert message in err


def test_due_tag_lists_only_the_due_decisions_with_that_tag(capsys, conn):
    db.add_decision(conn, title="client due", prediction="x", confidence=70, review_on=TODAY, tags=["client"], now=NOW)
    db.add_decision(conn, title="hiring due", prediction="x", confidence=70, review_on=TODAY, tags=["hiring"], now=NOW)
    db.add_decision(
        conn, title="client later", prediction="x", confidence=70,
        review_on=TODAY + timedelta(days=5), tags=["client"], now=NOW,
    )
    code, out, err = run(capsys, "due", "--tag", "CLIENT")
    assert code == 0
    assert err == ""
    assert "client due" in out
    assert "hiring due" not in out
    assert "client later" not in out


def test_due_tag_quiet_signals_only_for_that_tag(capsys, conn):
    db.add_decision(conn, title="hiring due", prediction="x", confidence=70, review_on=TODAY, tags=["hiring"], now=NOW)
    assert run(capsys, "due", "--tag", "client", "--quiet") == (0, "", "")
    assert run(capsys, "due", "--tag", "hiring", "--quiet") == (1, "", "")


def test_due_tag_says_when_nothing_with_that_tag_is_due(capsys, conn):
    db.add_decision(conn, title="hiring due", prediction="x", confidence=70, review_on=TODAY, tags=["hiring"], now=NOW)
    code, out, _ = run(capsys, "due", "--tag", "client")
    assert code == 0
    assert out.strip() == "Nothing is due for review with tag client."


def test_due_tag_combines_with_within_and_json(capsys, conn):
    db.add_decision(
        conn, title="client soon", prediction="x", confidence=70,
        review_on=TODAY + timedelta(days=3), tags=["client"], now=NOW,
    )
    db.add_decision(
        conn, title="hiring soon", prediction="x", confidence=70,
        review_on=TODAY + timedelta(days=3), tags=["hiring"], now=NOW,
    )
    code, out, _ = run(capsys, "due", "--tag", "client", "--within", "7d", "--json")
    assert code == 0
    assert [row["title"] for row in json.loads(out)] == ["client soon"]


def test_due_tag_refuses_blank_text(capsys, conn):
    code, out, err = run(capsys, "due", "--tag", "   ")
    assert code == 1
    assert out == ""
    assert "tag cannot be empty" in err


def test_export_tag_writes_only_decisions_with_that_tag(capsys, conn):
    db.add_decision(conn, title="client one", prediction="x", confidence=70, review_on=TODAY, tags=["client"], now=NOW)
    db.add_decision(conn, title="hiring one", prediction="x", confidence=70, review_on=TODAY, tags=["hiring"], now=NOW)
    code, out, err = run(capsys, "export", "--tag", "Client")
    assert code == 0
    assert err == ""
    assert [row["title"] for row in csv.DictReader(io.StringIO(out))] == ["client one"]


def test_export_tag_with_no_decisions_writes_only_the_header(capsys, conn):
    db.add_decision(conn, title="hiring one", prediction="x", confidence=70, review_on=TODAY, tags=["hiring"], now=NOW)
    code, out, _ = run(capsys, "export", "--tag", "client")
    assert code == 0
    assert list(csv.DictReader(io.StringIO(out))) == []
    assert "title" in out.splitlines()[0]


def test_export_tag_combines_with_graded(capsys, conn):
    graded_id = db.add_decision(conn, title="graded client", prediction="x", confidence=70, review_on=TODAY, tags=["client"], now=NOW)
    db.grade_decision(conn, graded_id, "right", now=NOW)
    db.add_decision(conn, title="open client", prediction="x", confidence=70, review_on=TODAY, tags=["client"], now=NOW)
    code, out, _ = run(capsys, "export", "--tag", "client", "--graded")
    assert code == 0
    assert [row["title"] for row in csv.DictReader(io.StringIO(out))] == ["graded client"]


def test_export_tag_refuses_blank_text(capsys, conn):
    code, out, err = run(capsys, "export", "--tag", "  ")
    assert code == 1
    assert out == ""
    assert "tag cannot be empty" in err


def test_due_json_is_an_array_of_the_decisions_due(capsys, conn):
    db.add_decision(conn, title="due today", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    db.add_decision(conn, title="due tomorrow", prediction="x", confidence=70, review_on=TODAY + timedelta(days=1), now=NOW)
    code, out, err = run(capsys, "due", "--json")
    assert code == 0
    assert err == ""
    rows = json.loads(out)
    assert [row["title"] for row in rows] == ["due today"]
    assert rows[0]["confidence"] == 70


def test_due_json_is_an_empty_array_when_nothing_is_due(capsys):
    code, out, _ = run(capsys, "due", "--json")
    assert code == 0
    assert json.loads(out) == []


def test_due_json_with_within_includes_the_upcoming(capsys, conn):
    db.add_decision(conn, title="due today", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    db.add_decision(conn, title="in three days", prediction="x", confidence=70, review_on=TODAY + timedelta(days=3), now=NOW)
    db.add_decision(conn, title="in ten days", prediction="x", confidence=70, review_on=TODAY + timedelta(days=10), now=NOW)
    _, out, _ = run(capsys, "due", "--within", "7d", "--json")
    assert [row["title"] for row in json.loads(out)] == ["due today", "in three days"]


def test_due_json_and_quiet_together_are_refused(capsys, conn):
    code, out, err = run(capsys, "due", "--json", "--quiet")
    assert code == 2
    assert out == ""
    assert "not allowed with argument" in err


def test_stats_below_the_gate_shows_the_message_only(capsys, conn):
    seed(conn, [(70, "right")] * 9)
    code, out, _ = run(capsys, "stats")
    assert code == 0
    assert "Graded decisions: 9" in out
    assert "Grade at least 10 decisions to see calibration." in out
    assert "Brier" not in out


def test_stats_at_the_gate_shows_table_brier_and_insights(capsys, conn):
    seed(conn, SIX_PLUS_FOUR)
    code, out, err = run(capsys, "stats")
    assert code == 0
    assert err == ""
    assert "Graded decisions: 10" in out
    assert "BUCKET" in out and "HIT RATE" in out
    # 70-79 row: n 5, average 74.0%, hit rate 30.0%.
    assert "70-79" in out and "74.0%" in out and "30.0%" in out
    # Brier: (1.842 + 4 * 0.04) / 10 = 0.2002
    assert "Brier score: 0.200 (0 is perfect; lower is better)" in out
    assert "Hit rate counts right as 1, partly as 0.5 and wrong as 0." in out
    assert "70-79%: overconfident. You said 74.0% on average, but your hit rate was 30.0%." in out


def test_stats_json_at_the_gate(capsys, conn):
    seed(conn, SIX_PLUS_FOUR)
    code, out, _ = run(capsys, "stats", "--json")
    assert code == 0
    data = json.loads(out)
    assert data["graded"] == 10
    assert data["min_graded"] == 10
    assert data["ready"] is True
    assert data["brier_score"] == pytest.approx(0.2002, abs=1e-12)
    assert [bucket["range"] for bucket in data["buckets"]] == ["50-59", "60-69", "70-79", "80-89", "90-99"]
    seventies = data["buckets"][2]
    assert seventies == {
        "range": "70-79",
        "n": 5,
        "avg_confidence": 74.0,
        "hit_rate": 30.0,
        "verdict": "overconfident",
    }
    assert any(line.startswith("70-79%: overconfident") for line in data["insights"])


def test_stats_json_below_the_gate(capsys, conn):
    seed(conn, [(70, "right")] * 3)
    code, out, _ = run(capsys, "stats", "--json")
    assert code == 0
    data = json.loads(out)
    assert data == {
        "graded": 3,
        "deleted_graded": 0,
        "since": None,
        "tag": None,
        "min_graded": 10,
        "ready": False,
        "brier_score": None,
        "buckets": [],
        "insights": [],
    }


def test_stats_since_counts_only_recent_grades(capsys, conn):
    old = NOW - timedelta(days=120)
    for index in range(10):
        decision_id = db.add_decision(
            conn, title=f"old {index}", prediction="x", confidence=70, review_on=TODAY, now=old
        )
        db.grade_decision(conn, decision_id, "right", now=old)
    seed(conn, [(70, "right")] * 10)
    code, out, err = run(capsys, "stats", "--since", "90d")
    assert code == 0
    assert err == ""
    assert "Window: graded since 2026-09-25" in out
    assert "Graded decisions: 10" in out
    code, out, _ = run(capsys, "stats")
    assert "Window:" not in out
    assert "Graded decisions: 20" in out


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("0d", "between 1d and 36500d"),
        ("later", "--since takes"),
        ("2027-01-01", "in the future"),
    ],
)
def test_stats_since_refuses_a_bad_window(capsys, conn, text, message):
    code, out, err = run(capsys, "stats", "--since", text)
    assert code == 1
    assert out == ""
    assert message in err


def test_stats_json_reports_the_window(capsys, conn):
    seed(conn, [(70, "right")] * 3)
    code, out, _ = run(capsys, "stats", "--since", "90d", "--json")
    assert code == 0
    assert json.loads(out)["since"] == "2026-09-25"


def test_stats_tag_counts_only_decisions_with_that_tag(capsys, conn):
    for index in range(3):
        decision_id = db.add_decision(
            conn, title=f"ops {index}", prediction="x", confidence=70, review_on=TODAY, tags=["ops"], now=NOW
        )
        db.grade_decision(conn, decision_id, "right", now=NOW)
    seed(conn, [(70, "right")] * 2)
    code, out, err = run(capsys, "stats", "--tag", "OPS")
    assert code == 0
    assert err == ""
    assert "Tag: ops" in out
    assert "Graded decisions: 3" in out
    _, none, _ = run(capsys, "stats", "--tag", "nothing")
    assert "Graded decisions: 0" in none


def test_stats_json_reports_the_tag(capsys, conn):
    decision_id = db.add_decision(conn, title="ops", prediction="x", confidence=70, review_on=TODAY, tags=["ops"], now=NOW)
    db.grade_decision(conn, decision_id, "right", now=NOW)
    code, out, _ = run(capsys, "stats", "--tag", "ops", "--json")
    assert code == 0
    assert json.loads(out)["tag"] == "ops"


def test_stats_tag_refuses_blank_text(capsys, conn):
    seed(conn, [(70, "right")])
    code, out, err = run(capsys, "stats", "--tag", "   ")
    assert code == 1
    assert out == ""
    assert "tag cannot be empty" in err


def test_stats_says_how_many_deleted_graded_decisions_it_left_out(capsys, conn):
    ids = seed(conn, [(70, "right"), (60, "wrong")])
    db.delete_decision(conn, ids[1], now=NOW)
    code, out, err = run(capsys, "stats")
    assert code == 0
    assert err == ""
    assert "Graded decisions: 1" in out
    assert "Deleted and graded, so left out: 1 (journal list --deleted shows them)" in out


def test_stats_json_counts_deleted_graded_decisions(capsys, conn):
    ids = seed(conn, [(70, "right"), (60, "wrong")])
    db.delete_decision(conn, ids[1], now=NOW)
    code, out, _ = run(capsys, "stats", "--json")
    assert code == 0
    assert json.loads(out)["deleted_graded"] == 1


def test_stats_has_no_deleted_line_when_nothing_is_deleted(capsys, conn):
    seed(conn, [(70, "right")])
    code, out, _ = run(capsys, "stats")
    assert "Deleted and graded" not in out
    code, out, _ = run(capsys, "stats", "--json")
    assert json.loads(out)["deleted_graded"] == 0


def test_stats_deleted_count_follows_the_tag_filter(capsys, conn):
    _graded_with_tags(conn, "kept", 70, "right", ["client"])
    gone_client = _graded_with_tags(conn, "gone client", 60, "wrong", ["client"])
    gone_other = _graded_with_tags(conn, "gone other", 60, "wrong", ["archive"])
    db.delete_decision(conn, gone_client, now=NOW)
    db.delete_decision(conn, gone_other, now=NOW)
    code, out, _ = run(capsys, "stats", "--tag", "client")
    assert "Deleted and graded, so left out: 1" in out
    code, out, _ = run(capsys, "stats", "--tag", "hiring")
    assert "Deleted and graded" not in out


def test_stats_deleted_count_respects_the_window(capsys, conn):
    old = _graded_with_tags(conn, "old", 60, "wrong", [], when=NOW - timedelta(days=120))
    recent = _graded_with_tags(conn, "recent", 60, "wrong", [], when=NOW)
    db.delete_decision(conn, old, now=NOW)
    db.delete_decision(conn, recent, now=NOW)
    code, out, _ = run(capsys, "stats", "--since", "90d")
    assert code == 0
    assert "Deleted and graded, so left out: 1" in out


def test_stats_by_tag_counts_deleted_graded_decisions(capsys, conn):
    _seed_by_tag(conn)
    gone = _graded_with_tags(conn, "gone", 50, "wrong", ["client"])
    db.delete_decision(conn, gone, now=NOW)
    code, out, _ = run(capsys, "stats", "--by-tag")
    assert code == 0
    assert "Deleted and graded, so left out: 1" in out
    code, out, _ = run(capsys, "stats", "--by-tag", "--json")
    assert json.loads(out)["deleted_graded"] == 1


def _graded_with_tags(conn, title, confidence, outcome, tags, when=NOW):
    decision_id = db.add_decision(
        conn, title=title, prediction="x", confidence=confidence, review_on=TODAY, tags=tags or None, now=when
    )
    db.grade_decision(conn, decision_id, outcome, now=when)
    return decision_id


def _seed_by_tag(conn):
    """client: one shared right at 70 and nine wrong at 80, so 10 graded.
    hiring: the shared decision and one partly at 60, so 2 graded.
    One untagged right at 70. Twelve graded in all."""
    _graded_with_tags(conn, "shared", 70, "right", ["client", "hiring"])
    for index in range(9):
        _graded_with_tags(conn, f"client {index}", 80, "wrong", ["client"])
    _graded_with_tags(conn, "hiring only", 60, "partly", ["hiring"])
    _graded_with_tags(conn, "untagged", 70, "right", [])


def test_stats_by_tag_lists_each_tag_with_its_counts(capsys, conn):
    _seed_by_tag(conn)
    code, out, err = run(capsys, "stats", "--by-tag")
    assert code == 0
    assert err == ""
    assert "Graded decisions: 12" in out
    assert "Graded without a tag: 1" in out
    lines = out.splitlines()
    client = next(line for line in lines if line.startswith("client"))
    hiring = next(line for line in lines if line.startswith("hiring"))
    assert lines.index(client) < lines.index(hiring)
    assert client.split()[1] == "10"
    assert "79.0%" in client and "10.0%" in client and "overconfident" in client
    assert hiring.split()[1] == "2"
    assert "65.0%" in hiring and "75.0%" in hiring and "too few to judge" in hiring


def test_stats_by_tag_json_lists_the_rows(capsys, conn):
    _seed_by_tag(conn)
    code, out, _ = run(capsys, "stats", "--by-tag", "--json")
    assert code == 0
    body = json.loads(out)
    assert body["graded"] == 12
    assert body["untagged"] == 1
    by_tag = {row["tag"]: row for row in body["by_tag"]}
    assert by_tag["client"]["graded"] == 10
    assert by_tag["client"]["verdict"] == "overconfident"
    assert by_tag["hiring"]["graded"] == 2
    assert by_tag["hiring"]["verdict"] == "too few to judge"


def test_stats_by_tag_refuses_a_tag_filter(capsys, conn):
    _seed_by_tag(conn)
    code, out, err = run(capsys, "stats", "--by-tag", "--tag", "client")
    assert code == 2
    assert out == ""
    assert "not allowed with" in err


def test_stats_by_tag_says_when_nothing_is_tagged(capsys, conn):
    seed(conn, [(70, "right")])
    code, out, _ = run(capsys, "stats", "--by-tag")
    assert code == 0
    assert "No graded decision has a tag yet." in out
    assert "Graded without a tag: 1" in out


def test_stats_by_tag_respects_the_window(capsys, conn):
    _graded_with_tags(conn, "old", 70, "right", ["archive"], when=datetime(2026, 9, 1, 9, 30, tzinfo=timezone.utc))
    _graded_with_tags(conn, "recent", 70, "right", ["ops"])
    code, out, _ = run(capsys, "stats", "--by-tag", "--since", "30d")
    assert code == 0
    assert "Graded decisions: 1" in out
    assert "archive" not in out
    assert "ops" in out


def _seed_by_month(conn):
    """October: 70 right, 80 wrong, 60 partly. Average 70.0, hit rate 50.0, Brier 0.247.
    November: 90 right, 90 right, 50 wrong. Average 76.7, hit rate 66.7, Brier 0.090.
    December: ten at 80, all right. Average 80.0, hit rate 100.0, Brier 0.040. Ten is the gate, so no star."""
    october = datetime(2026, 10, 5, 9, 30, tzinfo=timezone.utc)
    november = datetime(2026, 11, 10, 9, 30, tzinfo=timezone.utc)
    december = datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)
    _graded_with_tags(conn, "oct right", 70, "right", [], when=october)
    _graded_with_tags(conn, "oct wrong", 80, "wrong", [], when=october)
    _graded_with_tags(conn, "oct partly", 60, "partly", [], when=october)
    _graded_with_tags(conn, "nov right", 90, "right", [], when=november)
    _graded_with_tags(conn, "nov right again", 90, "right", [], when=november)
    _graded_with_tags(conn, "nov wrong", 50, "wrong", [], when=november)
    for index in range(10):
        _graded_with_tags(conn, f"dec {index}", 80, "right", [], when=december)


def test_stats_by_month_has_one_row_per_month_oldest_first(capsys, conn):
    _seed_by_month(conn)
    code, out, err = run(capsys, "stats", "--by-month")
    assert code == 0 and err == ""
    assert "Graded decisions: 16" in out
    assert "Deleted and graded" not in out
    lines = out.splitlines()
    october = next(line for line in lines if line.startswith("2026-10"))
    november = next(line for line in lines if line.startswith("2026-11"))
    december = next(line for line in lines if line.startswith("2026-12"))
    assert lines.index(october) < lines.index(november) < lines.index(december)
    assert october.split() == ["2026-10", "*", "3", "70.0%", "50.0%", "0.247"]
    assert november.split() == ["2026-11", "*", "3", "76.7%", "66.7%", "0.090"]
    assert december.split() == ["2026-12", "10", "80.0%", "100.0%", "0.040"]
    assert "too small to read" in out


def test_stats_by_month_keeps_a_decision_in_its_creation_month_after_a_regrade(capsys, conn):
    decision_id = db.add_decision(
        conn, title="regraded", prediction="x", confidence=70, review_on=TODAY,
        now=datetime(2026, 10, 5, 9, 30, tzinfo=timezone.utc),
    )
    db.grade_decision(conn, decision_id, "right", now=datetime(2026, 10, 20, 9, 30, tzinfo=timezone.utc))
    db.grade_decision(conn, decision_id, "wrong", now=datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc))
    code, out, _ = run(capsys, "stats", "--by-month")
    assert code == 0
    assert "2026-12" not in out
    october = next(line for line in out.splitlines() if line.startswith("2026-10"))
    assert october.split() == ["2026-10", "*", "1", "70.0%", "0.0%", "0.490"]


def test_stats_by_month_filters_by_tag(capsys, conn):
    october = datetime(2026, 10, 5, 9, 30, tzinfo=timezone.utc)
    _graded_with_tags(conn, "client right", 70, "right", ["client"], when=october)
    _graded_with_tags(conn, "untagged wrong", 60, "wrong", [], when=october)
    _graded_with_tags(conn, "client later", 80, "right", ["client"], when=datetime(2026, 11, 2, 9, 30, tzinfo=timezone.utc))
    code, out, _ = run(capsys, "stats", "--by-month", "--tag", "client")
    assert code == 0
    assert "Tag: client" in out
    assert "Graded decisions: 2" in out
    october_row = next(line for line in out.splitlines() if line.startswith("2026-10"))
    november_row = next(line for line in out.splitlines() if line.startswith("2026-11"))
    assert october_row.split() == ["2026-10", "*", "1", "70.0%", "100.0%", "0.090"]
    assert november_row.split() == ["2026-11", "*", "1", "80.0%", "100.0%", "0.040"]


def test_stats_by_month_respects_the_since_window(capsys, conn):
    _seed_by_month(conn)
    code, out, _ = run(capsys, "stats", "--by-month", "--since", "2026-11-01")
    assert code == 0
    assert "Window: graded since 2026-11-01" in out
    assert "Graded decisions: 13" in out
    assert "2026-10" not in out
    assert "2026-11" in out and "2026-12" in out


def test_stats_by_month_says_how_many_deleted_graded_decisions_it_left_out(capsys, conn):
    october = datetime(2026, 10, 5, 9, 30, tzinfo=timezone.utc)
    _graded_with_tags(conn, "kept", 70, "right", [], when=october)
    gone = _graded_with_tags(conn, "gone", 70, "right", [], when=october)
    db.delete_decision(conn, gone, now=NOW)
    code, out, _ = run(capsys, "stats", "--by-month")
    assert code == 0
    assert "Graded decisions: 1" in out
    assert "Deleted and graded, so left out: 1 (journal list --deleted shows them)" in out


def test_stats_by_month_refuses_to_combine_with_by_tag(capsys, conn):
    code, out, err = run(capsys, "stats", "--by-month", "--by-tag")
    assert code == 2 and out == ""
    assert "not allowed with" in err


def test_stats_by_month_with_nothing_graded_says_so(capsys, conn):
    code, out, err = run(capsys, "stats", "--by-month")
    assert code == 0 and err == ""
    assert out.strip() == "No graded decisions in this window."


def test_stats_by_month_json_has_a_row_per_month(capsys, conn):
    _seed_by_month(conn)
    code, out, _ = run(capsys, "stats", "--by-month", "--json")
    assert code == 0
    body = json.loads(out)
    assert body["graded"] == 16
    assert body["deleted_graded"] == 0
    assert body["min_graded"] == 10
    rows = body["by_month"]
    assert [row["month"] for row in rows] == ["2026-10", "2026-11", "2026-12"]
    assert rows[0] == {
        "month": "2026-10",
        "graded": 3,
        "avg_stated": pytest.approx(70.0),
        "hit_rate": pytest.approx(50.0),
        "brier": pytest.approx(0.74 / 3),
        "small": True,
    }
    assert rows[2]["small"] is False
    assert rows[2]["hit_rate"] == pytest.approx(100.0)


def test_tags_lists_each_tag_with_its_counts(capsys, conn):
    _seed_by_tag(conn)
    code, out, err = run(capsys, "tags")
    assert code == 0
    assert err == ""
    lines = out.splitlines()
    client = next(line for line in lines if line.startswith("client"))
    hiring = next(line for line in lines if line.startswith("hiring"))
    assert lines.index(client) < lines.index(hiring)
    assert client.split()[1:] == ["10", "10", "0"]
    assert hiring.split()[1:] == ["2", "2", "0"]


def test_tags_counts_graded_and_open_and_skips_deleted(capsys, conn):
    graded = db.add_decision(conn, title="graded", prediction="x", confidence=70, review_on=TODAY, tags=["client"], now=NOW)
    db.grade_decision(conn, graded, "right", now=NOW)
    db.add_decision(conn, title="open", prediction="x", confidence=70, review_on=TODAY, tags=["client", "ops"], now=NOW)
    gone = db.add_decision(conn, title="gone", prediction="x", confidence=70, review_on=TODAY, tags=["archive"], now=NOW)
    db.delete_decision(conn, gone, now=NOW)
    code, out, _ = run(capsys, "tags")
    assert code == 0
    lines = out.splitlines()
    client = next(line for line in lines if line.startswith("client"))
    ops = next(line for line in lines if line.startswith("ops"))
    assert client.split()[1:] == ["2", "1", "1"]
    assert ops.split()[1:] == ["1", "0", "1"]
    assert not any(line.startswith("archive") for line in lines)


def test_tags_json_lists_the_counts(capsys, conn):
    _seed_by_tag(conn)
    code, out, _ = run(capsys, "tags", "--json")
    assert code == 0
    rows = {row["tag"]: row for row in json.loads(out)}
    assert rows["client"] == {"tag": "client", "decisions": 10, "graded": 10, "open": 0}
    assert rows["hiring"] == {"tag": "hiring", "decisions": 2, "graded": 2, "open": 0}


def test_tags_says_when_no_decision_has_a_tag(capsys, conn):
    seed(conn, [(70, "right")])
    code, out, _ = run(capsys, "tags")
    assert code == 0
    assert out.strip() == "No decision has a tag yet."
    code, out, _ = run(capsys, "tags", "--json")
    assert json.loads(out) == []


def test_rename_tag_says_how_many_decisions_it_changed(capsys, conn):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70", "--tag", "clinet")
    run(capsys, "add", "Hire Pat", "--expect", "offer accepted", "--confidence", "70", "--tag", "Clinet")
    run(capsys, "add", "Hire Lee", "--expect", "offer accepted", "--confidence", "70", "--tag", "clinet")
    run(capsys, "delete", "3")
    code, out, err = run(capsys, "rename-tag", "clinet", "client")
    assert code == 0 and err == ""
    assert out == 'Renamed tag "clinet" to "client" on 3 decisions (1 deleted).\n'


def test_rename_tag_uses_the_singular_for_one_decision(capsys, conn):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70", "--tag", "clinet")
    code, out, _ = run(capsys, "rename-tag", "clinet", "client")
    assert code == 0
    assert out == 'Renamed tag "clinet" to "client" on 1 decision.\n'


def test_rename_tag_shows_in_tags_and_in_show_json_history(capsys, conn):
    run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70", "--tag", "clinet")
    run(capsys, "rename-tag", "clinet", "client")
    code, out, _ = run(capsys, "tags", "--json")
    assert [row["tag"] for row in json.loads(out)] == ["client"]
    code, out, _ = run(capsys, "show", "1", "--json")
    assert code == 0
    assert [(row["tag"], row["action"]) for row in json.loads(out)["tag_history"]] == [
        ("clinet", "added"),
        ("clinet", "removed"),
        ("client", "added"),
    ]


def test_rename_tag_refuses_an_unknown_tag_and_changes_nothing(capsys, conn):
    _seed_by_tag(conn)
    code, out, err = run(capsys, "rename-tag", "ghost", "client")
    assert code == 1 and out == ""
    assert "no decision has the tag" in err
    code, out, _ = run(capsys, "tags", "--json")
    rows = {row["tag"]: row["decisions"] for row in json.loads(out)}
    assert rows["client"] == 10


def test_rename_tag_refuses_the_same_name(capsys, conn):
    _seed_by_tag(conn)
    code, out, err = run(capsys, "rename-tag", "Client", "client")
    assert code == 1 and out == ""
    assert "same" in err


def test_rename_tag_refuses_a_blank_name(capsys, conn):
    _seed_by_tag(conn)
    code, out, err = run(capsys, "rename-tag", "client", "  ")
    assert code == 1 and out == ""
    assert "tag cannot be empty" in err


def test_rename_tag_needs_both_names(capsys, conn):
    code, _, _ = run(capsys, "rename-tag", "client")
    assert code == 2


def test_version_prints_the_package_version_and_exits_0(capsys):
    code, out, err = run(capsys, "--version")
    assert code == 0 and err == ""
    assert out == f"journal {__version__}\n"


def test_help_lists_the_version_flag(capsys):
    code, out, _ = run(capsys, "--help")
    assert code == 0
    assert "--version" in out


def test_no_command_is_a_usage_error(capsys):
    code, _, err = run(capsys)
    assert code == 2
    assert "COMMAND" in err


def test_unknown_command_is_a_usage_error(capsys):
    code, _, err = run(capsys, "frobnicate")
    assert code == 2
    assert "invalid choice" in err


def test_help_exits_cleanly(capsys):
    code, out, _ = run(capsys, "--help")
    assert code == 0
    assert "usage: journal" in out
    for command in ("add", "edit", "due", "grade", "list", "show", "delete", "export", "stats"):
        assert command in out


def test_piped_output_is_utf8_even_with_a_non_utf8_locale_default(conn):
    # Regression: with stdout piped, Python used the Windows code page and wrote the
    # e-acute as the single byte 0xE9, which is not UTF-8.
    result = subprocess.run(
        [sys.executable, "-m", "journal", "add", "Café move", "--expect", "x", "--confidence", "60"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "Recorded decision 1: Café move".encode("utf-8") in result.stdout


def test_python_dash_m_entry_point_runs_against_the_scratch_folder(conn):
    # Runs the real entry point in a child process. DECISION_JOURNAL_DIR is inherited
    # from the autouse fixture, so the child also stays out of the real default folder.
    result = subprocess.run(
        [sys.executable, "-m", "journal", "stats"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "Grade at least 10 decisions to see calibration." in result.stdout


def test_filtered_empty_list_names_the_filter(capsys, conn):
    db.add_decision(conn, title="open one", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    code, out, _ = run(capsys, "list", "--graded")
    assert code == 0
    assert out.strip() == "No graded decisions."
    code, out, _ = run(capsys, "list", "--open")
    assert "open one" in out


def test_list_limit_shows_the_newest_rows_and_says_how_many_were_left_out(capsys, conn):
    for index in range(5):
        db.add_decision(conn, title=f"row {index}", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    code, out, err = run(capsys, "list", "--limit", "2")
    assert code == 0
    assert "row 3" in out and "row 4" in out
    assert "row 2" not in out
    assert "Showing the 2 most recent of 5 decisions" in err


def test_list_limit_applies_to_json(capsys, conn):
    for index in range(3):
        db.add_decision(conn, title=f"row {index}", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    code, out, _ = run(capsys, "list", "--json", "--limit", "1")
    assert code == 0
    assert [row["title"] for row in json.loads(out)] == ["row 2"]


@pytest.mark.parametrize("value", ["0", "-3", "many"])
def test_list_limit_must_be_a_positive_whole_number(capsys, value):
    code, _, err = run(capsys, "list", "--limit", value)
    assert code == 2
    assert "takes a whole number of 1 or more" in err


def test_first_add_names_the_file_and_the_grading_step(capsys, conn):
    code, out, _ = run(capsys, "add", "Hire Sam", "--expect", "offer accepted", "--confidence", "70")
    assert code == 0
    assert f"Journal file: {db.db_path()}" in out
    assert "Grade it on 2027-03-24 with: journal grade 1 right|partly|wrong" in out


def test_later_adds_do_not_repeat_the_file_line(capsys, conn):
    run(capsys, "add", "first", "--expect", "x", "--confidence", "70")
    code, out, _ = run(capsys, "add", "second", "--expect", "x", "--confidence", "70")
    assert code == 0
    assert "Journal file:" not in out
    assert "Grade it on 2027-03-24 with: journal grade 2 right|partly|wrong" in out


def test_running_with_no_command_explains_the_tool(capsys):
    code, _, err = run(capsys)
    assert code == 2
    assert "Record decisions with a confidence" in err
    assert "Run journal COMMAND --help" in err


def test_bad_flags_give_the_reason_without_the_usage_block(capsys):
    code, _, err = run(capsys, "add", "Flip", "--expect", "x", "--confidence", "45")
    assert code == 2
    assert "usage:" not in err
    assert "confidence 45 is outside 50 to 99" in err
    assert "See journal add --help" in err


def test_bad_outcome_word_gives_the_choices_without_the_usage_block(capsys, conn):
    db.add_decision(conn, title="word", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    code, _, err = run(capsys, "grade", "1", "maybe")
    assert code == 2
    assert "usage:" not in err
    assert "invalid choice: 'maybe'" in err
    assert all(word in err for word in ("right", "partly", "wrong"))


def test_unknown_id_says_where_to_find_ids(capsys):
    code, _, err = run(capsys, "show", "5")
    assert code == 1
    assert "no decision with id 5" in err
    assert "journal list" in err


def test_long_titles_keep_list_and_due_rows_within_80_columns(capsys, conn):
    long_title = (
        "Switch the regional billing provider to a cheaper vendor once the contract review finishes in spring"
    )
    db.add_decision(conn, title=long_title, prediction="x", confidence=70, review_on=TODAY, now=NOW)
    db.add_decision(conn, title="Hire Sam", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    _, listed, _ = run(capsys, "list")
    _, due, _ = run(capsys, "due")
    for table in (listed, due):
        assert all(len(line) <= 80 for line in table.splitlines())
    assert "..." in listed.splitlines()[1]
    assert "Hire Sam" in listed.splitlines()[2]
    _, shown, _ = run(capsys, "show", "1")
    assert long_title in shown
    _, as_json, _ = run(capsys, "list", "--json")
    assert json.loads(as_json)[0]["title"] == long_title


def test_export_guards_text_that_a_spreadsheet_would_run_as_a_formula(capsys, conn):
    db.add_decision(
        conn,
        title='=HYPERLINK("https://example.com")',
        prediction="+1 vendor",
        confidence=70,
        review_on=TODAY,
        reasoning="-see note",
        now=NOW,
    )
    _, out, _ = run(capsys, "export")
    row = next(csv.DictReader(io.StringIO(out)))
    assert row["title"] == '\'=HYPERLINK("https://example.com")'
    assert row["prediction"] == "'+1 vendor"
    assert row["reasoning"] == "'-see note"
    assert row["confidence"] == "70"
    assert row["review_on"] == "2026-12-24"
