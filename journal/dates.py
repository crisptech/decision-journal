"""Review dates: "90d" (days from today) or an ISO date such as 2027-03-01.

Every function takes ``today`` so the rules can be tested without the real clock.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from .errors import JournalError

DEFAULT_REVIEW_IN = "90d"
MAX_REVIEW_DAYS = 36500

_DAYS = re.compile(r"[0-9]+d")
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def parse_review_in(text: str, today: date) -> date:
    """Turn "90d" into today plus 90 days."""
    value = text.strip()
    if not _DAYS.fullmatch(value):
        raise JournalError(f"--review-in takes a number of days such as 90d, got {text!r}")
    days = int(value[:-1])
    if not 1 <= days <= MAX_REVIEW_DAYS:
        raise JournalError(f"--review-in must be between 1d and {MAX_REVIEW_DAYS}d, got {text!r}")
    return today + timedelta(days=days)


def parse_since(text: str, today: date, flag: str = "--since") -> date:
    """Turn "90d" into the day 90 days before today, or take an ISO date that is today or earlier.

    ``flag`` names the option in error messages, so list --until can reuse this rule.
    """
    value = text.strip()
    if _DAYS.fullmatch(value):
        days = int(value[:-1])
        if not 1 <= days <= MAX_REVIEW_DAYS:
            raise JournalError(f"{flag} must be between 1d and {MAX_REVIEW_DAYS}d, got {text!r}")
        return today - timedelta(days=days)
    if not _ISO_DATE.fullmatch(value):
        raise JournalError(
            f"{flag} takes a number of days such as 90d or a date such as 2026-09-01, got {text!r}"
        )
    try:
        since = date.fromisoformat(value)
    except ValueError:
        raise JournalError(f"{flag} {value} is not a real calendar date") from None
    if since > today:
        raise JournalError(f"{flag} {value} is in the future; use today or an earlier date")
    return since


def parse_within(text: str, today: date) -> date:
    """Turn "7d" into the day 7 days after today, for due --within."""
    value = text.strip()
    if not _DAYS.fullmatch(value):
        raise JournalError(f"--within takes a number of days such as 7d, got {text!r}")
    days = int(value[:-1])
    if not 1 <= days <= MAX_REVIEW_DAYS:
        raise JournalError(f"--within must be between 1d and {MAX_REVIEW_DAYS}d, got {text!r}")
    return today + timedelta(days=days)


def parse_review_on(text: str, today: date) -> date:
    """Parse an ISO date (YYYY-MM-DD) that is today or later."""
    value = text.strip()
    if not _ISO_DATE.fullmatch(value):
        raise JournalError(f"--review-on takes a date such as 2027-03-01, got {text!r}")
    try:
        review = date.fromisoformat(value)
    except ValueError:
        raise JournalError(f"--review-on {value} is not a real calendar date") from None
    if review < today:
        raise JournalError(f"--review-on {value} is in the past; use today or a later date")
    return review


def resolve_review_date(review_in: str | None, review_on: str | None, today: date) -> date:
    """Work out the review date from the two options; 90 days when neither is given."""
    if review_in is not None and review_on is not None:
        raise JournalError("use --review-in or --review-on, not both")
    if review_on is not None:
        return parse_review_on(review_on, today)
    return parse_review_in(review_in if review_in is not None else DEFAULT_REVIEW_IN, today)
