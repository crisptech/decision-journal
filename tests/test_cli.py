import json
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from journal import db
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


def test_grade_twice_is_refused(capsys, conn):
    db.add_decision(conn, title="once", prediction="x", confidence=70, review_on=TODAY, now=NOW)
    run(capsys, "grade", "1", "right")
    code, _, err = run(capsys, "grade", "1", "wrong")
    assert code == 1
    assert "already graded as right" in err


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
    }


def test_list_when_empty(capsys):
    code, out, _ = run(capsys, "list")
    assert code == 0
    assert out.strip() == "No decisions match."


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
        "min_graded": 10,
        "ready": False,
        "brier_score": None,
        "buckets": [],
        "insights": [],
    }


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
    for command in ("add", "due", "grade", "list", "show", "stats"):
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
