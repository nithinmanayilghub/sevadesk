# The numbers (story 10.1, FR-35, FR-36): code calculates every number the Owner sees. The AI only
# chose WHAT to count (request.py); it never sees a result.
#
# One answer, step by step:
#   1. Each period becomes two moments on the Business clock: [first day 00:00, last day + 1, 00:00).
#   2. bookings gives its Bookings in groups (booking_totals). Each group has a count and a sum.
#   3. This file keeps the groups the question asks for, and adds them up.
# A total and its split come from the SAME groups, so the parts always add up to the total.
#
# assistant owns no tables and no rules (AR-1): "expired", "active Technician" and the Business clock
# all come from the module that owns them. Read only: no lock, no write.
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import get_args

from sqlalchemy.orm import Session

from app.modules.accounts import service as accounts_service
from app.modules.accounts.schemas import Actor
from app.modules.assistant.request import DateRange, Period, ReportRequest, Topic, date_range
from app.modules.bookings import service as bookings_service
from app.modules.bookings.schemas import BookingState, BookingTotal
from app.modules.business import service as business_service
from app.modules.business.schemas import BusinessClock, ServiceOut
from app.modules.inbox import service as inbox_service

# Which Bookings each topic counts (effective states). An overdue request is "expired", so
# "requested" here means: still waiting for an answer.
_STATES: dict[Topic, frozenset[str]] = {
    "completed_jobs": frozenset({"completed"}),
    "bookings_by_status": frozenset(get_args(BookingState)),
    "waiting_requests": frozenset({"requested"}),
}


class UnknownService(ValueError):
    """The report request names a Service that this Business does not have."""


@dataclass(frozen=True)
class Line:
    """One part of a split: a Service or a Technician."""

    label: str | None  # the Service name, or the User's email; None = no Technician
    count: int
    value_paise: int | None  # only for completed_jobs
    by_status: dict[BookingState, int] | None  # only for bookings_by_status, over all statuses


@dataclass(frozen=True)
class PeriodResult:
    """The numbers of one period."""

    period: Period | None  # None = all time (waiting requests: now)
    dates: DateRange | None
    finished: bool  # False: the last day is today or later, so the number can still change
    count: int
    value_paise: int | None
    by_status: dict[BookingState, int] | None
    lines: tuple[Line, ...]  # empty without a split


@dataclass(frozen=True)
class Report:
    request: ReportRequest
    service_name: str | None  # the Service filter, by name
    results: tuple[PeriodResult, ...]  # one; or two for a comparison: the period, then compare_to
    # The first result minus the second. None without a comparison.
    count_difference: int | None
    value_difference_paise: int | None


def calculate(session: Session, actor: Actor, request: ReportRequest, clock: BusinessClock) -> Report:
    """The exact answer to a checked report request. The caller is in the Business's tenant scope.

    clock: read once by the caller, so "yesterday" is the same day for the AI and for this code.
    Each front door below checks the Role again."""
    services = business_service.list_services(session, actor).services
    names = {service.service_id: service.name for service in services}
    if request.service_id is not None and request.service_id not in names:
        raise UnknownService

    periods = [request.period]
    if request.compare_to is not None:
        periods.append(request.compare_to)
    results = tuple(_result(session, actor, request, period, clock, services) for period in periods)

    count_difference = value_difference = None
    if request.compare_to is not None:
        first, second = results
        count_difference = first.count - second.count
        if first.value_paise is not None and second.value_paise is not None:
            value_difference = first.value_paise - second.value_paise
    service_name = names[request.service_id] if request.service_id is not None else None
    return Report(request, service_name, results, count_difference, value_difference)


def _result(
    session: Session,
    actor: Actor,
    request: ReportRequest,
    period: Period | None,
    clock: BusinessClock,
    services: list[ServiceOut],
) -> PeriodResult:
    dates = date_range(period, clock.today) if period is not None else None
    start, end = _moments(dates, clock)
    finished = dates is None or dates.last < clock.today
    if request.topic == "new_conversations":
        count = inbox_service.count_new_conversations(session, actor, start, end)
        return PeriodResult(period, dates, finished, count, None, None, ())

    states = _STATES[request.topic] if request.status is None else {request.status}
    groups = [
        group
        for group in bookings_service.booking_totals(session, actor, clock.now, start, end)
        if group.state in states and (request.service_id is None or group.service_id == request.service_id)
    ]
    total = _add_up(None, groups, request)
    lines = _split(session, request, groups, services)
    return PeriodResult(period, dates, finished, total.count, total.value_paise, total.by_status, lines)


def _moments(dates: DateRange | None, clock: BusinessClock) -> tuple[datetime | None, datetime | None]:
    """The days as moments on the Business clock. The end is 00:00 of the day AFTER the last day,
    and it is left out, so 23:59:59 on the last day still counts."""
    if dates is None:
        return None, None
    return clock.midnight(dates.first), clock.midnight(dates.last + timedelta(days=1))


def _add_up(label: str | None, groups: list[BookingTotal], request: ReportRequest) -> Line:
    by_status: dict[BookingState, int] | None = None
    if request.topic == "bookings_by_status" and request.status is None:
        counts = {state: sum(g.count for g in groups if g.state == state) for state in get_args(BookingState)}
        by_status = {state: count for state, count in counts.items() if count > 0}
    return Line(
        label=label,
        count=sum(group.count for group in groups),
        value_paise=sum(group.price_paise for group in groups) if request.topic == "completed_jobs" else None,
        by_status=by_status,
    )


def _split(
    session: Session, request: ReportRequest, groups: list[BookingTotal], services: list[ServiceOut]
) -> tuple[Line, ...]:
    """One Line for each Service or Technician, the biggest first.

    Every active one is listed, also with 0: "How many jobs did Ravi do?" needs an answer when they
    did none. An inactive one is listed only when it has Bookings, so the parts still add up."""
    if request.split_by is None:
        return ()
    key: Callable[[BookingTotal], uuid.UUID | None]
    labels: dict[uuid.UUID | None, str | None]
    if request.split_by == "service":
        key = _service_of
        used = {key(group) for group in groups}
        labels = {
            s.service_id: s.name
            for s in services
            if (s.is_active or s.service_id in used) and request.service_id in (None, s.service_id)
        }
    else:
        key = _technician_of
        used = {key(group) for group in groups}
        active = accounts_service.active_technician_ids(session)
        # Emails are added here, after the AI call: the AI never gets one (FR-37).
        labels = {**accounts_service.member_emails(session, {*active, *(i for i in used if i is not None)})}
        if None in used:
            labels[None] = None  # Bookings with no Technician get their own line
    lines = [_add_up(label, [g for g in groups if key(g) == k], request) for k, label in labels.items()]
    return tuple(sorted(lines, key=lambda line: (-line.count, -(line.value_paise or 0), line.label or "")))


def _service_of(group: BookingTotal) -> uuid.UUID:
    return group.service_id


def _technician_of(group: BookingTotal) -> uuid.UUID | None:
    return group.technician_membership_id
