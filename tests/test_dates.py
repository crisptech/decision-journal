from datetime import date

import pytest

from journal.dates import (
    DEFAULT_REVIEW_IN,
    parse_review_in,
    parse_review_on,
    resolve_review_date,
)
from journal.errors import JournalError

TODAY = date(2026, 12, 24)


def test_review_in_90_days_crosses_the_year_end():
    assert parse_review_in("90d", TODAY) == date(2027, 3, 24)


def test_review_in_one_day():
    assert parse_review_in("1d", TODAY) == date(2026, 12, 25)


@pytest.mark.parametrize("text", ["0d", "-5d", "90", "90 days", "2w", "", "d", "1.5d"])
def test_review_in_rejects_anything_but_a_positive_day_count(text):
    with pytest.raises(JournalError, match="--review-in"):
        parse_review_in(text, TODAY)


def test_review_in_rejects_more_than_the_cap():
    with pytest.raises(JournalError, match="between 1d and 36500d"):
        parse_review_in("36501d", TODAY)


def test_review_on_iso_date():
    assert parse_review_on("2027-03-01", TODAY) == date(2027, 3, 1)


def test_review_on_today_is_accepted():
    assert parse_review_on("2026-12-24", TODAY) == TODAY


def test_review_on_in_the_past_is_refused():
    with pytest.raises(JournalError, match="in the past"):
        parse_review_on("2026-12-23", TODAY)


@pytest.mark.parametrize("text", ["2027-02-30", "2027-13-01"])
def test_review_on_must_be_a_real_calendar_date(text):
    with pytest.raises(JournalError, match="not a real calendar date"):
        parse_review_on(text, TODAY)


@pytest.mark.parametrize("text", ["2027/03/01", "March 1", "27-03-01", "2027-3-1"])
def test_review_on_must_be_iso_format(text):
    with pytest.raises(JournalError, match="--review-on takes a date"):
        parse_review_on(text, TODAY)


def test_default_review_is_90_days():
    assert DEFAULT_REVIEW_IN == "90d"
    assert resolve_review_date(None, None, TODAY) == date(2027, 3, 24)


def test_resolve_uses_review_on_when_given():
    assert resolve_review_date(None, "2027-03-01", TODAY) == date(2027, 3, 1)


def test_resolve_refuses_both_options():
    with pytest.raises(JournalError, match="not both"):
        resolve_review_date("90d", "2027-03-01", TODAY)
