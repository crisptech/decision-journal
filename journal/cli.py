"""Command line interface: argument parsing, output formatting and exit codes.

Exit status: 0 on success, 1 for a refusal or a missing record, 2 for bad arguments.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sqlite3
import sys
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

from . import db, stats
from .dates import DEFAULT_REVIEW_IN, resolve_review_date
from .errors import JournalError

Handler = Callable[[sqlite3.Connection, argparse.Namespace, date], int]


def _confidence_arg(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"confidence must be a whole number from 50 to 99, got {text!r}"
        ) from None
    if not db.MIN_CONFIDENCE <= value <= db.MAX_CONFIDENCE:
        raise argparse.ArgumentTypeError(
            f"confidence {value} is outside 50 to 99 (below 50 you would just flip the claim)"
        )
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="journal",
        description=(
            "Record decisions with a confidence, grade them later, and see how well "
            "your confidence matches what happened."
        ),
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    add = commands.add_parser("add", help="record a decision")
    add.add_argument("title", help="what you decided")
    add.add_argument("--expect", required=True, metavar="TEXT", help="what you expect to happen")
    add.add_argument(
        "--confidence",
        required=True,
        type=_confidence_arg,
        metavar="50-99",
        help="percent chance you are right, from 50 to 99",
    )
    add.add_argument("--reasoning", metavar="TEXT", help="why you decided this (optional)")
    when = add.add_mutually_exclusive_group()
    when.add_argument(
        "--review-in",
        metavar="DAYS",
        help=f"review after this many days, such as 90d (default {DEFAULT_REVIEW_IN})",
    )
    when.add_argument("--review-on", metavar="YYYY-MM-DD", help="review on this date")
    add.set_defaults(handler=cmd_add)

    due = commands.add_parser("due", help="show ungraded decisions whose review date has arrived")
    due.set_defaults(handler=cmd_due)

    grade = commands.add_parser("grade", help="record how a decision turned out")
    grade.add_argument("id", type=int, help="decision id from list")
    grade.add_argument("outcome", choices=db.OUTCOMES, help="right, partly or wrong")
    grade.add_argument("--note", metavar="TEXT", help="what happened (optional)")
    grade.set_defaults(handler=cmd_grade)

    listing = commands.add_parser("list", help="list decisions, oldest first")
    state = listing.add_mutually_exclusive_group()
    state.add_argument("--open", action="store_true", help="only decisions not yet graded")
    state.add_argument("--graded", action="store_true", help="only graded decisions")
    listing.add_argument("--json", action="store_true", help="print JSON instead of a table")
    listing.set_defaults(handler=cmd_list)

    show = commands.add_parser("show", help="show one decision in full")
    show.add_argument("id", type=int, help="decision id from list")
    show.set_defaults(handler=cmd_show)

    stat = commands.add_parser("stats", help="calibration: stated confidence against outcomes")
    stat.add_argument("--json", action="store_true", help="print JSON instead of text")
    stat.set_defaults(handler=cmd_stats)

    return parser


def main(argv: Sequence[str] | None = None, *, today: date | None = None) -> int:
    """Run one command and return its exit status. ``today`` is injectable for tests."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exit_request:
        return int(exit_request.code or 0)

    day = today if today is not None else date.today()
    try:
        conn = db.connect()
    except (OSError, sqlite3.Error, JournalError) as exc:
        print(f"error: cannot open the journal at {db.db_path()}: {exc}", file=sys.stderr)
        return 1
    try:
        handler: Handler = args.handler
        return handler(conn, args, day)
    except (JournalError, sqlite3.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()


def run() -> None:
    """Console entry point. Writes UTF-8 even when output is piped to a file."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())


def cmd_add(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    review = resolve_review_date(args.review_in, args.review_on, today)
    decision_id = db.add_decision(
        conn,
        title=args.title,
        prediction=args.expect,
        confidence=args.confidence,
        review_on=review,
        reasoning=args.reasoning,
    )
    decision = db.get_decision(conn, decision_id)
    assert decision is not None
    print(f"Recorded decision {decision.id}: {decision.title}")
    print(f"Confidence {decision.confidence}%. Review on {decision.review_on}.")
    return 0


def cmd_due(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    rows = db.due_decisions(conn, today)
    if not rows:
        print("Nothing is due for review.")
        return 0
    print(_decision_table(rows))
    return 0


def cmd_grade(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    decision = db.grade_decision(conn, args.id, args.outcome, note=args.note)
    print(f"Graded decision {decision.id} as {decision.outcome}: {decision.title}")
    return 0


def cmd_list(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    status = "open" if args.open else "graded" if args.graded else "all"
    rows = db.list_decisions(conn, status)
    if args.json:
        print(json.dumps([dataclasses.asdict(row) for row in rows], indent=2))
        return 0
    if not rows:
        print("No decisions match.")
        return 0
    print(_decision_table(rows))
    return 0


def cmd_show(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    decision = db.get_decision(conn, args.id)
    if decision is None:
        raise JournalError(f"no decision with id {args.id}")
    fields = [
        ("Title", decision.title),
        ("Expected", decision.prediction),
        ("Reasoning", decision.reasoning or "-"),
        ("Confidence", f"{decision.confidence}%"),
        ("Created", decision.created_at),
        ("Review on", decision.review_on),
        ("Outcome", decision.outcome or "not graded yet"),
        ("Graded at", decision.graded_at or "-"),
        ("Note", decision.outcome_note or "-"),
    ]
    width = max(len(label) for label, _ in fields)
    print(f"Decision {decision.id}")
    for label, value in fields:
        print(f"  {label.ljust(width)}  {value}")
    return 0


def cmd_stats(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    pairs = [(row.confidence, row.outcome) for row in db.list_decisions(conn, "graded")]
    calibration = stats.summarize(pairs)
    insights = stats.insight_lines(calibration)

    if args.json:
        print(json.dumps(_stats_json(calibration, insights), indent=2))
        return 0

    print(f"Graded decisions: {calibration.graded}")
    if not calibration.ready:
        print(f"Grade at least {stats.MIN_GRADED} decisions to see calibration.")
        return 0

    rows = [
        [
            bucket.label,
            str(bucket.n),
            _pct_or_dash(bucket.avg_confidence),
            _pct_or_dash(bucket.hit_rate),
            bucket.verdict,
        ]
        for bucket in calibration.buckets
    ]
    print()
    print(_format_table(["BUCKET", "N", "AVG STATED", "HIT RATE", "VERDICT"], rows))
    print()
    print(f"Brier score: {calibration.brier:.3f} (0 is perfect; lower is better)")
    print("Hit rate counts right as 1, partly as 0.5 and wrong as 0.")
    print()
    for line in insights:
        print(line)
    return 0


def _stats_json(calibration: stats.Calibration, insights: list[str]) -> dict[str, Any]:
    return {
        "graded": calibration.graded,
        "min_graded": stats.MIN_GRADED,
        "ready": calibration.ready,
        "brier_score": calibration.brier,
        "buckets": [
            {
                "range": bucket.label,
                "n": bucket.n,
                "avg_confidence": bucket.avg_confidence,
                "hit_rate": bucket.hit_rate,
                "verdict": bucket.verdict,
            }
            for bucket in calibration.buckets
        ],
        "insights": insights,
    }


def _decision_table(rows: list[db.Decision]) -> str:
    headers = ["ID", "CONFIDENCE", "REVIEW ON", "OUTCOME", "TITLE"]
    body = [
        [str(row.id), f"{row.confidence}%", row.review_on, row.outcome or "-", row.title]
        for row in rows
    ]
    return _format_table(headers, body)


def _format_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))

    def render(cells: list[str]) -> str:
        padded = [cell.ljust(widths[index]) for index, cell in enumerate(cells[:-1])]
        return "  ".join(padded + [cells[-1]]).rstrip()

    return "\n".join([render(headers)] + [render(row) for row in rows])


def _pct_or_dash(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f}%"
