# The report request (story 10.1, FR-35, FR-36): the form the AI fills in for one question.
#
#   "How many AC jobs did we finish last month?"
#     -> topic: completed_jobs, service_id: <the AC Service>, period: last_month
#
# The AI only fills in this form. It never writes SQL and never gives a number. The form is
# untrusted input, like any request body: a form that breaks one rule is refused as a whole. We
# never repair it, because a repaired form could answer a different question than the Owner asked.
#
# date_range turns a period word into dates. Code does this, not the AI: an AI is bad at dates.
# Pure code: no database, no clock. "today" is given, and it must be the BUSINESS date (AR-5).
import uuid
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, model_validator

from app.modules.bookings.schemas import BookingState

Topic = Literal["completed_jobs", "bookings_by_status", "new_conversations", "waiting_requests"]
Split = Literal["service", "technician"]
PeriodKind = Literal[
    "today",
    "yesterday",
    "tomorrow",
    "this_week",
    "last_week",
    "next_week",
    "this_month",
    "last_month",
    "this_year",
    "last_year",
    "last_7_days",
    "last_30_days",
    "dates",
]

# Which splits each topic has. A request has no Technician yet, and a chat has neither.
SPLITS: dict[Topic, frozenset[Split]] = {
    "completed_jobs": frozenset({"service", "technician"}),
    "bookings_by_status": frozenset({"service", "technician"}),
    "waiting_requests": frozenset({"service"}),
    "new_conversations": frozenset(),
}

# Dates outside these years are a mistake (and year 9999 plus one day would crash).
FIRST_YEAR, LAST_YEAR = 2000, 2100


class Period(BaseModel):
    """A stretch of days: a word ("last_month"), or "dates" with the first and the last day."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: PeriodKind
    # Only with "dates". Both days are included.
    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def check_dates(self) -> Self:
        given = (self.start_date, self.end_date)
        if self.kind != "dates":
            if given != (None, None):
                raise ValueError("only the kind 'dates' takes dates")
            return self
        if self.start_date is None or self.end_date is None:
            raise ValueError("the kind 'dates' needs both dates")
        if self.start_date > self.end_date:
            raise ValueError("the first day is after the last day")
        if self.start_date.year < FIRST_YEAR or self.end_date.year > LAST_YEAR:
            raise ValueError("the year is out of range")
        return self


class ReportRequest(BaseModel):
    """What to count. None means "not asked": no filter, no split, all time, no comparison."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    topic: Topic
    status: BookingState | None = None  # count only the Bookings in this state
    service_id: uuid.UUID | None = None  # count only this Service
    split_by: Split | None = None
    period: Period | None = None  # None = all time (waiting requests: waiting now)
    compare_to: Period | None = None

    @model_validator(mode="after")
    def check_topic_rules(self) -> Self:
        if self.split_by is not None and self.split_by not in SPLITS[self.topic]:
            raise ValueError("this topic does not have this split")
        if self.topic == "new_conversations" and self.service_id is not None:
            raise ValueError("a Conversation has no Service")
        if self.status is not None and self.topic != "bookings_by_status":
            raise ValueError("only bookings_by_status takes a status")
        if self.compare_to is not None and self.period is None:
            raise ValueError("a comparison needs two periods")
        return self


@dataclass(frozen=True)
class DateRange:
    first: date
    last: date  # included


def date_range(period: Period, today: date) -> DateRange:
    """The first and the last day of this period, both included. A week starts on Monday."""
    monday = today - timedelta(days=today.weekday())  # weekday(): Monday = 0
    match period.kind:
        case "today":
            return DateRange(today, today)
        case "yesterday":
            return _days(today - timedelta(days=1), 1)
        case "tomorrow":
            return _days(today + timedelta(days=1), 1)
        case "this_week":
            return _days(monday, 7)
        case "last_week":
            return _days(monday - timedelta(days=7), 7)
        case "next_week":
            return _days(monday + timedelta(days=7), 7)
        case "this_month":
            return _month_of(today)
        case "last_month":
            # The day before the 1st is always in the month before, also in January.
            return _month_of(today.replace(day=1) - timedelta(days=1))
        case "this_year":
            return _year(today.year)
        case "last_year":
            return _year(today.year - 1)
        case "last_7_days":  # today and the 6 days before it
            return _days(today - timedelta(days=6), 7)
        case "last_30_days":
            return _days(today - timedelta(days=29), 30)
        case "dates":
            assert period.start_date is not None and period.end_date is not None  # check_dates
            return DateRange(period.start_date, period.end_date)


def _days(first: date, count: int) -> DateRange:
    return DateRange(first, first + timedelta(days=count - 1))


def _month_of(day: date) -> DateRange:
    _, length = monthrange(day.year, day.month)  # 28 to 31, leap years too
    return DateRange(day.replace(day=1), day.replace(day=length))


def _year(year: int) -> DateRange:
    return DateRange(date(year, 1, 1), date(year, 12, 31))
