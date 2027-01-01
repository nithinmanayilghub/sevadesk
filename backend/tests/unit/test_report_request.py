# The report request (story 10.1, FR-35, FR-36): the form the AI fills in, and its dates.
# The AI's answer is untrusted input: a form that breaks a rule is refused, never repaired.
from datetime import date

import pytest
from pydantic import ValidationError

from app.modules.assistant.request import DateRange, Period, ReportRequest, date_range

WEDNESDAY = date(2026, 12, 2)
SERVICE_ID = "0197c1de-0000-7000-8000-000000000001"


def _range(first: str, last: str) -> DateRange:
    return DateRange(first=date.fromisoformat(first), last=date.fromisoformat(last))


@pytest.mark.parametrize(
    ("kind", "first", "last"),
    [
        ("today", "2026-12-02", "2026-12-02"),
        ("yesterday", "2026-12-01", "2026-12-01"),
        ("tomorrow", "2026-12-03", "2026-12-03"),
        ("this_week", "2026-11-30", "2026-12-06"),
        ("last_week", "2026-11-23", "2026-11-29"),
        ("next_week", "2026-12-07", "2026-12-13"),
        ("this_month", "2026-12-01", "2026-12-31"),
        ("last_month", "2026-11-01", "2026-11-30"),
        ("this_year", "2026-01-01", "2026-12-31"),
        ("last_year", "2025-01-01", "2025-12-31"),
        ("last_7_days", "2026-11-26", "2026-12-02"),
        ("last_30_days", "2026-11-03", "2026-12-02"),
    ],
)
def test_period_words_become_dates(kind, first, last):
    assert date_range(Period(kind=kind), WEDNESDAY) == _range(first, last)


def test_given_dates_are_used_as_they_are():
    period = Period(kind="dates", start_date="2026-11-05", end_date="2026-11-07")
    assert date_range(period, WEDNESDAY) == _range("2026-11-05", "2026-11-07")


@pytest.mark.parametrize("today", [date(2026, 11, 30), date(2026, 12, 6)], ids=["monday", "sunday"])
def test_monday_and_sunday_are_in_the_same_week(today):
    assert date_range(Period(kind="this_week"), today) == _range("2026-11-30", "2026-12-06")


def test_last_month_in_january_is_december():
    assert date_range(Period(kind="last_month"), date(2027, 1, 31)) == _range("2026-12-01", "2026-12-31")


def test_last_month_on_the_31st_can_be_short():
    assert date_range(Period(kind="last_month"), date(2026, 3, 31)) == _range("2026-02-01", "2026-02-28")


def test_this_month_knows_a_leap_february():
    assert date_range(Period(kind="this_month"), date(2028, 2, 10)) == _range("2028-02-01", "2028-02-29")


TODAY = {"kind": "today"}


@pytest.mark.parametrize(
    "good",
    [
        {"topic": "completed_jobs"},
        {"topic": "completed_jobs", "split_by": "technician", "period": TODAY, "compare_to": {"kind": "yesterday"}},
        {"topic": "bookings_by_status", "split_by": "service", "service_id": SERVICE_ID},
        {"topic": "waiting_requests", "split_by": "service"},
        {"topic": "new_conversations", "period": TODAY},
    ],
)
def test_good_request_is_accepted(good):
    assert ReportRequest.model_validate(good).topic == good["topic"]


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param({"topic": "revenue"}, id="unknown topic"),
        pytest.param({"topic": "completed_jobs", "sql": "SELECT 1"}, id="unknown field"),
        pytest.param({"topic": "completed_jobs", "service_id": "AC service"}, id="service name, not an id"),
        pytest.param({"topic": "new_conversations", "split_by": "technician"}, id="chats have no split"),
        pytest.param({"topic": "new_conversations", "service_id": SERVICE_ID}, id="chats have no Service"),
        pytest.param({"topic": "waiting_requests", "split_by": "technician"}, id="requests have no Technician"),
        pytest.param({"topic": "completed_jobs", "compare_to": TODAY}, id="compare without a period"),
        pytest.param({"topic": "completed_jobs", "status": "cancelled"}, id="finished jobs have one status"),
        pytest.param({"topic": "new_conversations", "status": "cancelled"}, id="chats have no Booking status"),
        pytest.param({"topic": "bookings_by_status", "status": "lost"}, id="unknown status"),
        pytest.param({"topic": "completed_jobs", "period": {"kind": "last_decade"}}, id="unknown period"),
        pytest.param({"topic": "completed_jobs", "period": {"kind": "dates"}}, id="dates without dates"),
        pytest.param(
            {"topic": "completed_jobs", "period": {"kind": "dates", "start_date": "2026-11-05"}}, id="only one date"
        ),
        pytest.param(
            {
                "topic": "completed_jobs",
                "period": {"kind": "dates", "start_date": "2026-11-07", "end_date": "2026-11-05"},
            },
            id="end before start",
        ),
        pytest.param(
            {
                "topic": "completed_jobs",
                "period": {"kind": "dates", "start_date": "0001-01-01", "end_date": "9999-12-31"},
            },
            id="year out of range",
        ),
        pytest.param(
            {
                "topic": "completed_jobs",
                "period": {"kind": "today", "start_date": "2026-11-05", "end_date": "2026-11-05"},
            },
            id="a word and dates disagree",
        ),
    ],
)
def test_bad_request_is_refused(bad):
    with pytest.raises(ValidationError):
        ReportRequest.model_validate(bad)
