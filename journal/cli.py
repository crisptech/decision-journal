"""Command line interface: argument parsing, output formatting and exit codes.

Exit status: 0 on success, 1 for a refusal, a missing record or (for ``due --quiet``) something
due, 2 for bad arguments.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import json
import sqlite3
import sys
from collections.abc import Callable, Sequence
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, NoReturn, TextIO

from . import __version__, db, stats
from .dates import DEFAULT_REVIEW_IN, parse_since, parse_within, resolve_review_date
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


TITLE_COLUMN_WIDTH = 40
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class _Parser(argparse.ArgumentParser):
    """Usage errors give the reason and where to look, not the whole usage block."""

    def error(self, message: str) -> NoReturn:
        self.exit(2, f"{self.prog}: error: {message}\nSee {self.prog} --help.\n")


def _limit_arg(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"takes a whole number of 1 or more, got {text!r}")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="journal",
        description=(
            "Record decisions with a confidence, grade them later, and see how well "
            "your confidence matches what happened."
        ),
        epilog="Run journal COMMAND --help for one command's options.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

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
    add.add_argument(
        "--tag", action="append", metavar="TEXT", help="a tag for the decision; repeat for more"
    )
    when = add.add_mutually_exclusive_group()
    when.add_argument(
        "--review-in",
        metavar="DAYS",
        help=f"review after this many days, such as 90d (default {DEFAULT_REVIEW_IN})",
    )
    when.add_argument("--review-on", metavar="YYYY-MM-DD", help="review on this date")
    add.set_defaults(handler=cmd_add)

    edit = commands.add_parser(
        "edit", help="change a decision's title, expectation, reasoning or review date"
    )
    edit.add_argument("id", type=int, help="decision id from list")
    edit.add_argument("--title", metavar="TEXT", help="new title")
    edit.add_argument("--expect", metavar="TEXT", help="new expectation")
    edit.add_argument("--reasoning", metavar="TEXT", help="new reasoning; empty text clears it")
    edit_when = edit.add_mutually_exclusive_group()
    edit_when.add_argument("--review-in", metavar="DAYS", help="review this many days from today")
    edit_when.add_argument("--review-on", metavar="YYYY-MM-DD", help="new review date")
    edit_tags = edit.add_mutually_exclusive_group()
    edit_tags.add_argument(
        "--tag", action="append", metavar="TEXT", help="replace the tags with these; repeat for more"
    )
    edit_tags.add_argument("--clear-tags", action="store_true", help="remove every tag")
    edit.set_defaults(handler=cmd_edit)

    due = commands.add_parser("due", help="show ungraded decisions whose review date has arrived")
    due.add_argument(
        "--within",
        metavar="WINDOW",
        help="also list decisions whose review date falls within WINDOW days, such as 7d",
    )
    due.add_argument("--tag", metavar="TEXT", help="only decisions with this tag, ignoring case")
    due_output = due.add_mutually_exclusive_group()
    due_output.add_argument(
        "--quiet",
        action="store_true",
        help="print nothing; exit 1 if anything is due (or coming up with --within), 0 otherwise (for a scheduler)",
    )
    due_output.add_argument("--json", action="store_true", help="print JSON instead of a table")
    due.set_defaults(handler=cmd_due)

    grade = commands.add_parser(
        "grade", help="record how a decision turned out, or change an earlier grade"
    )
    grade.add_argument("id", type=int, help="decision id from list")
    grade.add_argument("outcome", choices=db.OUTCOMES, help="right, partly or wrong")
    grade.add_argument("--note", metavar="TEXT", help="what happened (optional)")
    grade.set_defaults(handler=cmd_grade)

    listing = commands.add_parser("list", help="list decisions, oldest first")
    state = listing.add_mutually_exclusive_group()
    state.add_argument("--open", action="store_true", help="only decisions not yet graded")
    state.add_argument("--graded", action="store_true", help="only graded decisions")
    state.add_argument(
        "--deleted", action="store_true", help="only deleted decisions, to find an id to restore"
    )
    listing.add_argument("--json", action="store_true", help="print JSON instead of a table")
    listing.add_argument(
        "--limit", type=_limit_arg, metavar="N", help="show only the N most recent decisions"
    )
    listing.add_argument(
        "--since",
        metavar="WINDOW",
        help="only decisions created since WINDOW (UTC date), such as 30d or 2026-09-01",
    )
    listing.add_argument(
        "--until",
        metavar="WINDOW",
        help="only decisions created up to WINDOW (UTC date), such as 7d or 2026-09-30",
    )
    listing.add_argument("--tag", metavar="TEXT", help="only decisions with this tag, ignoring case")
    listing.set_defaults(handler=cmd_list)

    finder = commands.add_parser(
        "find", help="find decisions whose title, expectation, reasoning, tag or a grade note contains TEXT"
    )
    finder.add_argument("text", metavar="TEXT", help="words to look for, ignoring case")
    finder.add_argument("--json", action="store_true", help="print JSON instead of a table")
    finder.set_defaults(handler=cmd_find)

    show = commands.add_parser("show", help="show one decision in full, with its grade history")
    show.add_argument("id", type=int, help="decision id from list")
    show.add_argument("--json", action="store_true", help="print JSON instead of text")
    show.set_defaults(handler=cmd_show)

    delete = commands.add_parser(
        "delete", help="hide a decision from list, due, export and stats; the row stays in the file"
    )
    delete.add_argument("id", type=int, help="decision id from list")
    delete.set_defaults(handler=cmd_delete)

    restore = commands.add_parser("restore", help="bring a deleted decision back, with its grades")
    restore.add_argument("id", type=int, help="id of a deleted decision")
    restore.set_defaults(handler=cmd_restore)

    dump = commands.add_parser(
        "dump", help="write every decision as JSON, deleted ones included, with its grades and tags"
    )
    dump.add_argument("--out", metavar="PATH", help="file to write; prints to the screen if omitted")
    dump.add_argument("--force", action="store_true", help="overwrite the file if it exists")
    dump.set_defaults(handler=cmd_dump)

    export = commands.add_parser("export", help="write live decisions to CSV")
    export.add_argument(
        "--out", metavar="PATH", help="file to write; prints to the screen if omitted"
    )
    export.add_argument("--force", action="store_true", help="overwrite the file if it exists")
    export.add_argument("--tag", metavar="TEXT", help="only decisions with this tag, ignoring case")
    export_state = export.add_mutually_exclusive_group()
    export_state.add_argument("--open", action="store_true", help="only decisions not yet graded")
    export_state.add_argument("--graded", action="store_true", help="only graded decisions")
    export.set_defaults(handler=cmd_export)

    stat = commands.add_parser("stats", help="calibration: stated confidence against outcomes")
    stat.add_argument("--json", action="store_true", help="print JSON instead of text")
    stat.add_argument(
        "--since",
        metavar="WINDOW",
        help="only count decisions graded since WINDOW, such as 90d or 2026-09-01",
    )
    scope = stat.add_mutually_exclusive_group()
    scope.add_argument("--tag", metavar="TEXT", help="only count decisions with this tag, ignoring case")
    scope.add_argument(
        "--by-tag",
        action="store_true",
        help="one row per tag: graded count, average stated confidence and hit rate",
    )
    stat.add_argument(
        "--by-month",
        action="store_true",
        help="one row per month the decision was recorded: graded count, average stated, hit rate and Brier score",
    )
    stat.set_defaults(handler=cmd_stats)

    tag_list = commands.add_parser("tags", help="list every tag in use, with how many decisions carry it")
    tag_list.add_argument("--json", action="store_true", help="print JSON instead of a table")
    tag_list.set_defaults(handler=cmd_tags)

    rename = commands.add_parser(
        "rename-tag", help="rename a tag on every decision that has it, deleted ones included"
    )
    rename.add_argument("old", help="tag to rename")
    rename.add_argument("new", help="name to give it; a decision that already has it keeps one copy")
    rename.set_defaults(handler=cmd_rename_tag)

    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    today: date | None = None,
    utc_today: date | None = None,
) -> int:
    """Run one command and return its exit status.

    ``today`` is the local calendar day, and ``utc_today`` is the UTC day that the window
    commands (--since, --until, stats --since) count from. Both are injectable for tests.
    """
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        if getattr(args, "by_tag", False) and getattr(args, "by_month", False):
            parser.error("argument --by-month: not allowed with argument --by-tag")
    except SystemExit as exit_request:
        return int(exit_request.code or 0)
    if args.command is None:
        parser.print_help(sys.stderr)
        return 2

    day = today if today is not None else date.today()
    # Window filters compare against UTC dates, so they count from the UTC day. A test that
    # pins only ``today`` gets the same day for both clocks.
    if utc_today is not None:
        window_day = utc_today
    elif today is not None:
        window_day = today
    else:
        window_day = datetime.now(timezone.utc).date()
    args.utc_today = window_day
    try:
        conn = db.connect()
    except (OSError, sqlite3.Error, JournalError) as exc:
        print(f"error: cannot open the journal at {db.db_path()}: {exc}", file=sys.stderr)
        return 1
    try:
        handler: Handler = args.handler
        return handler(conn, args, day)
    except (JournalError, sqlite3.Error, OSError) as exc:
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
        tags=args.tag or (),
    )
    decision = db.get_decision(conn, decision_id)
    assert decision is not None
    print(f"Recorded decision {decision.id}: {decision.title}")
    print(f"Confidence {decision.confidence}%. Review on {decision.review_on}.")
    if decision.id == 1:
        print(f"Journal file: {db.db_path()}")
    print(f"Grade it on {decision.review_on} with: journal grade {decision.id} right|partly|wrong")
    return 0


def cmd_edit(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    review = None
    if args.review_in is not None or args.review_on is not None:
        review = resolve_review_date(args.review_in, args.review_on, today)
    # Check the tags before any change, so a bad tag leaves the words as they were.
    tags = None
    if args.clear_tags:
        tags = []
    elif args.tag is not None:
        tags = db.normalize_tags(args.tag)
    words_changed = any(value is not None for value in (args.title, args.expect, args.reasoning, review))
    if words_changed or tags is None:
        decision = db.edit_decision(
            conn,
            args.id,
            title=args.title,
            prediction=args.expect,
            reasoning=args.reasoning,
            review_on=review,
        )
    if tags is not None:
        db.set_tags(conn, args.id, tags)
        decision = db.get_decision(conn, args.id)
        assert decision is not None
    print(f"Updated decision {decision.id}: {decision.title}")
    print(f"Expected: {decision.prediction}. Review on {decision.review_on}.")
    return 0


def cmd_due(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    horizon = parse_within(args.within, today) if args.within else None
    tag = db.normalize_tag(args.tag) if args.tag is not None else None
    rows = db.due_decisions(conn, today, horizon, tag=tag)
    if args.quiet:
        return 1 if rows else 0
    if args.json:
        tags_map = db.tags_by_id(conn)
        print(json.dumps([_decision_json(row, tags_map.get(row.id, ())) for row in rows], indent=2))
        return 0
    if not rows:
        scope = f" with tag {tag}" if tag is not None else ""
        if horizon is None:
            print(f"Nothing is due for review{scope}.")
        else:
            print(f"Nothing is due or coming up by {horizon.isoformat()}{scope}.")
        return 0
    if horizon is not None:
        print(f"Due or coming up by {horizon.isoformat()}:")
        print()
    print(_decision_table(rows))
    return 0


def cmd_grade(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    before = db.get_decision(conn, args.id)
    decision = db.grade_decision(conn, args.id, args.outcome, note=args.note)
    if before is not None and before.outcome is not None:
        print(
            f"Changed decision {decision.id} from {before.outcome} to {decision.outcome}: "
            f"{decision.title}"
        )
        print("The latest grade counts in stats. show lists every grade.")
    else:
        print(f"Graded decision {decision.id} as {decision.outcome}: {decision.title}")
    return 0


def cmd_list(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    status = "open" if args.open else "graded" if args.graded else "all"
    if args.deleted:
        status = "deleted"
    tag = db.normalize_tag(args.tag) if args.tag is not None else None
    rows = db.list_decisions(conn, status, tag=tag)
    since = parse_since(args.since, args.utc_today) if args.since else None
    until = parse_since(args.until, args.utc_today, flag="--until") if args.until else None
    if since is not None and until is not None and since > until:
        raise JournalError(
            f"--since {since.isoformat()} is later than --until {until.isoformat()}"
        )
    if since is not None:
        rows = [row for row in rows if _created_on(row) >= since]
    if until is not None:
        rows = [row for row in rows if _created_on(row) <= until]
    shown = rows if args.limit is None else rows[-args.limit :]
    if args.limit is not None and len(rows) > args.limit:
        print(
            f"Showing the {args.limit} most recent of {len(rows)} decisions. "
            "Leave out --limit to see all.",
            file=sys.stderr,
        )
    if args.json:
        tags_map = db.tags_by_id(conn)
        print(json.dumps([_decision_json(row, tags_map.get(row.id, ())) for row in shown], indent=2))
        return 0
    if not rows:
        if tag is not None:
            print(f'No decisions tagged "{tag}".')
        elif since is not None or until is not None:
            print(_no_created_message(since, until))
        else:
            print(_empty_list_message(status))
        return 0
    print(_decision_table(shown))
    return 0


def cmd_find(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    rows = db.search_decisions(conn, args.text)
    if not rows:
        print(f'No decisions match "{args.text.strip()}".', file=sys.stderr)
        return 1
    if args.json:
        tags_map = db.tags_by_id(conn)
        print(json.dumps([_decision_json(row, tags_map.get(row.id, ())) for row in rows], indent=2))
        return 0
    print(_decision_table(rows))
    return 0


def _no_created_message(since: date | None, until: date | None) -> str:
    if since is not None and until is not None:
        return f"No decisions created from {since.isoformat()} to {until.isoformat()}."
    if since is not None:
        return f"No decisions created since {since.isoformat()}."
    return f"No decisions created up to {until.isoformat()}."


def _empty_list_message(status: str) -> str:
    if status == "open":
        return "No open decisions."
    if status == "graded":
        return "No graded decisions."
    if status == "deleted":
        return "No deleted decisions."
    return "No decisions yet. Record one with: journal add TITLE --expect TEXT --confidence N"


def cmd_show(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    decision = db.get_decision(conn, args.id)
    if decision is None:
        raise db.missing_decision(args.id)
    if args.json:
        print(json.dumps(_decision_with_history(conn, decision), indent=2))
        return 0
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
        ("Tags", ", ".join(db.tags_of(conn, decision.id)) or "-"),
    ]
    width = max(len(label) for label, _ in fields)
    print(f"Decision {decision.id}")
    for label, value in fields:
        print(f"  {label.ljust(width)}  {value}")
    history = db.grade_history(conn, decision.id)
    if history:
        print("  Grade history:")
        for event in history:
            note = f"  {event.outcome_note}" if event.outcome_note else ""
            print(f"    {event.graded_at}  {event.outcome}{note}")
    return 0


def cmd_delete(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    decision = db.delete_decision(conn, args.id)
    print(f"Deleted decision {decision.id}: {decision.title}")
    print("It is hidden from list, due, export and stats. The row stays in the journal file.")
    print(f"Restore it with: journal restore {decision.id}")
    return 0


def cmd_restore(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    decision = db.restore_decision(conn, args.id)
    print(f"Restored decision {decision.id}: {decision.title}")
    print("It is back in list, due, export and stats, with its grades unchanged.")
    return 0


def cmd_export(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    status = "open" if args.open else "graded" if args.graded else "all"
    rows = db.list_decisions(conn, status, tag=args.tag)
    tags_map = db.tags_by_id(conn)
    if args.out is None:
        _write_csv(sys.stdout, rows, tags_map)
        return 0
    path = Path(args.out)
    if path.exists() and not args.force:
        raise JournalError(f"{path} already exists; use --force to overwrite it")
    with path.open("w", newline="", encoding="utf-8") as handle:
        _write_csv(handle, rows, tags_map)
    noun = "decision" if len(rows) == 1 else "decisions"
    print(f"Exported {len(rows)} {noun} to {path}")
    return 0


def cmd_dump(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    decisions = []
    for decision, deleted_at in db.dump_decisions(conn):
        body = _decision_with_history(conn, decision)
        body["deleted_at"] = deleted_at
        decisions.append(body)
    text = json.dumps(
        {
            "format": "decision-journal-dump",
            "schema_version": db.SCHEMA_VERSION,
            "decisions": decisions,
        },
        indent=2,
    )
    if args.out is None:
        print(text)
        return 0
    path = Path(args.out)
    if path.exists() and not args.force:
        raise JournalError(f"{path} already exists; use --force to overwrite it")
    path.write_text(text + "\n", encoding="utf-8")
    noun = "decision" if len(decisions) == 1 else "decisions"
    print(f"Dumped {len(decisions)} {noun} to {path}")
    return 0


def cmd_stats(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    since = parse_since(args.since, args.utc_today) if args.since else None
    if args.by_tag:
        return _stats_by_tag(conn, args.json, since)
    tag = db.normalize_tag(args.tag) if args.tag is not None else None
    if args.by_month:
        return _stats_by_month(conn, args.json, tag, since)
    graded = db.list_decisions(conn, "graded", tag=tag)
    if since is not None:
        graded = [row for row in graded if _graded_on(row) >= since]
    pairs = [(row.confidence, row.outcome) for row in graded]
    calibration = stats.summarize(pairs)
    insights = stats.insight_lines(calibration)
    deleted = _deleted_graded(conn, tag, since)

    if args.json:
        print(json.dumps(_stats_json(calibration, insights, since, tag, deleted), indent=2))
        return 0

    if since is not None:
        print(f"Window: graded since {since.isoformat()}")
    if tag is not None:
        print(f"Tag: {tag}")
    print(f"Graded decisions: {calibration.graded}")
    if deleted:
        print(f"Deleted and graded, so left out: {deleted} (journal list --deleted shows them)")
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


def cmd_tags(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    counts = db.tag_counts(conn)
    if args.json:
        print(
            json.dumps(
                [
                    {"tag": count.tag, "decisions": count.decisions, "graded": count.graded, "open": count.open}
                    for count in counts
                ],
                indent=2,
            )
        )
        return 0
    if not counts:
        print("No decision has a tag yet.")
        return 0
    rows = [[count.tag, str(count.decisions), str(count.graded), str(count.open)] for count in counts]
    print(_format_table(["TAG", "DECISIONS", "GRADED", "OPEN"], rows))
    return 0


def cmd_rename_tag(conn: sqlite3.Connection, args: argparse.Namespace, today: date) -> int:
    result = db.rename_tag(conn, args.old, args.new)
    noun = "decision" if result.decisions == 1 else "decisions"
    deleted = f" ({result.deleted} deleted)" if result.deleted else ""
    print(f'Renamed tag "{result.old}" to "{result.new}" on {result.decisions} {noun}{deleted}.')
    return 0


def _deleted_graded(conn: sqlite3.Connection, tag: str | None, since: date | None) -> int:
    """Graded decisions that are deleted, so stats leaves them out. Same tag and window as stats."""
    rows = [row for row in db.list_decisions(conn, "deleted", tag=tag) if row.outcome is not None]
    if since is not None:
        rows = [row for row in rows if _graded_on(row) >= since]
    return len(rows)


def _write_csv(stream: TextIO, rows: list[db.Decision], tags: dict[int, tuple[str, ...]]) -> None:
    fieldnames = [field.name for field in dataclasses.fields(db.Decision)]
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow([*fieldnames, "tags"])
    for row in rows:
        values = dataclasses.asdict(row)
        cells = ["" if values[name] is None else _csv_safe(values[name]) for name in fieldnames]
        cells.append(_csv_safe("; ".join(tags.get(row.id, ()))))
        writer.writerow(cells)


def _decision_json(row: db.Decision, tags: tuple[str, ...]) -> dict[str, Any]:
    return {**dataclasses.asdict(row), "tags": list(tags)}


def _decision_with_history(conn: sqlite3.Connection, decision: db.Decision) -> dict[str, Any]:
    body = _decision_json(decision, db.tags_of(conn, decision.id))
    body["grade_history"] = [dataclasses.asdict(event) for event in db.grade_history(conn, decision.id)]
    body["tag_history"] = [dataclasses.asdict(event) for event in db.tag_history(conn, decision.id)]
    return body


def _csv_safe(value: object) -> object:
    """A leading apostrophe stops a spreadsheet reading the cell as a formula."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _created_on(row: db.Decision) -> date:
    return datetime.fromisoformat(row.created_at).date()


def _graded_on(row: db.Decision) -> date:
    """The day of the latest grade. The journal stores grade times in UTC, so this is the UTC day."""
    return datetime.fromisoformat(row.graded_at).date()


def _stats_json(
    calibration: stats.Calibration,
    insights: list[str],
    since: date | None,
    tag: str | None,
    deleted_graded: int,
) -> dict[str, Any]:
    return {
        "graded": calibration.graded,
        "deleted_graded": deleted_graded,
        "since": since.isoformat() if since else None,
        "tag": tag,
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


def _stats_by_tag(conn: sqlite3.Connection, as_json: bool, since: date | None) -> int:
    graded = db.list_decisions(conn, "graded")
    if since is not None:
        graded = [row for row in graded if _graded_on(row) >= since]
    summaries, untagged = _tag_summaries(graded, db.tags_by_id(conn))
    deleted = _deleted_graded(conn, None, since)

    if as_json:
        print(json.dumps(_by_tag_json(summaries, untagged, since, len(graded), deleted), indent=2))
        return 0

    if since is not None:
        print(f"Window: graded since {since.isoformat()}")
    print(f"Graded decisions: {len(graded)}")
    if deleted:
        print(f"Deleted and graded, so left out: {deleted} (journal list --deleted shows them)")
    if summaries:
        rows = [
            [
                summary.tag,
                str(summary.graded),
                _pct_or_dash(summary.avg_confidence),
                _pct_or_dash(summary.hit_rate),
                summary.verdict,
            ]
            for summary in summaries
        ]
        print()
        print(_format_table(["TAG", "GRADED", "AVG STATED", "HIT RATE", "VERDICT"], rows))
        print()
        print("A decision with two tags counts under each of them.")
        print("Hit rate counts right as 1, partly as 0.5 and wrong as 0.")
        print(f"A verdict needs at least {stats.MIN_GRADED} graded decisions for the tag.")
    else:
        print("No graded decision has a tag yet.")
    print(f"Graded without a tag: {untagged} (left out of the table)")
    return 0


def _stats_by_month(
    conn: sqlite3.Connection, as_json: bool, tag: str | None, since: date | None
) -> int:
    graded = db.list_decisions(conn, "graded", tag=tag)
    if since is not None:
        graded = [row for row in graded if _graded_on(row) >= since]
    months = _month_rows(graded)
    deleted = _deleted_graded(conn, tag, since)
    deleted_line = f"Deleted and graded, so left out: {deleted} (journal list --deleted shows them)"

    if as_json:
        print(json.dumps(_by_month_json(months, since, tag, len(graded), deleted), indent=2))
        return 0

    if since is not None:
        print(f"Window: graded since {since.isoformat()}")
    if tag is not None:
        print(f"Tag: {tag}")
    if not graded:
        print("No graded decisions in this window.")
        if deleted:
            print(deleted_line)
        return 0
    print(f"Graded decisions: {len(graded)}")
    if deleted:
        print(deleted_line)
    rows = [
        [
            row.month + (" *" if row.small else ""),
            str(row.graded),
            _pct_or_dash(row.avg_confidence),
            _pct_or_dash(row.hit_rate),
            f"{row.brier:.3f}",
        ]
        for row in months
    ]
    print()
    print(_format_table(["MONTH", "GRADED", "AVG STATED", "HIT RATE", "BRIER"], rows))
    print()
    if any(row.small for row in months):
        print(f"Months marked * have fewer than {stats.MIN_GRADED} graded decisions: too small to read.")
    print("Hit rate counts right as 1, partly as 0.5 and wrong as 0.")
    return 0


@dataclasses.dataclass(frozen=True)
class _MonthRow:
    month: str  # YYYY-MM, the month the decisions were recorded in
    graded: int
    avg_confidence: float  # percent
    hit_rate: float  # percent
    brier: float | None
    small: bool  # fewer than stats.MIN_GRADED graded decisions


def _month_rows(graded: list[db.Decision]) -> list[_MonthRow]:
    """One row per month the graded decisions were recorded in, oldest first.

    A decision counts in the month it was recorded, so a regrade never moves it. ``stats.tag_summary``
    summarizes any group of decisions; its name is historical.
    """
    groups: dict[str, list[db.Decision]] = {}
    for row in graded:
        groups.setdefault(_created_on(row).strftime("%Y-%m"), []).append(row)
    rows = []
    for month in sorted(groups):
        pairs = [(row.confidence, row.outcome) for row in groups[month]]
        summary = stats.tag_summary(month, pairs)
        rows.append(
            _MonthRow(
                month=month,
                graded=summary.graded,
                avg_confidence=summary.avg_confidence,
                hit_rate=summary.hit_rate,
                brier=stats.brier_score(pairs),
                small=summary.graded < stats.MIN_GRADED,
            )
        )
    return rows


def _by_month_json(
    rows: list[_MonthRow], since: date | None, tag: str | None, graded: int, deleted_graded: int
) -> dict[str, Any]:
    return {
        "graded": graded,
        "deleted_graded": deleted_graded,
        "since": since.isoformat() if since else None,
        "tag": tag,
        "min_graded": stats.MIN_GRADED,
        "by_month": [
            {
                "month": row.month,
                "graded": row.graded,
                "avg_stated": row.avg_confidence,
                "hit_rate": row.hit_rate,
                "brier": row.brier,
                "small": row.small,
            }
            for row in rows
        ],
    }


def _tag_summaries(
    graded: list[db.Decision], tags: dict[int, tuple[str, ...]]
) -> tuple[list[stats.TagSummary], int]:
    """One summary per tag, most-graded first, and how many graded decisions have no tag."""
    groups: dict[str, list[tuple[int, str]]] = {}
    untagged = 0
    for row in graded:
        row_tags = tags.get(row.id, ())
        if not row_tags:
            untagged += 1
        for tag in row_tags:
            groups.setdefault(tag, []).append((row.confidence, row.outcome))
    summaries = [stats.tag_summary(tag, pairs) for tag, pairs in groups.items()]
    summaries.sort(key=lambda summary: (-summary.graded, summary.tag))
    return summaries, untagged


def _by_tag_json(
    summaries: list[stats.TagSummary],
    untagged: int,
    since: date | None,
    graded: int,
    deleted_graded: int,
) -> dict[str, Any]:
    return {
        "graded": graded,
        "deleted_graded": deleted_graded,
        "since": since.isoformat() if since else None,
        "untagged": untagged,
        "min_graded": stats.MIN_GRADED,
        "by_tag": [
            {
                "tag": summary.tag,
                "graded": summary.graded,
                "avg_confidence": summary.avg_confidence,
                "hit_rate": summary.hit_rate,
                "verdict": summary.verdict,
            }
            for summary in summaries
        ],
    }


def _shorten(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 3] + "..."


def _decision_table(rows: list[db.Decision]) -> str:
    headers = ["ID", "CONFIDENCE", "REVIEW ON", "OUTCOME", "TITLE"]
    body = [
        [
            str(row.id),
            f"{row.confidence}%",
            row.review_on,
            row.outcome or "-",
            _shorten(row.title, TITLE_COLUMN_WIDTH),
        ]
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
