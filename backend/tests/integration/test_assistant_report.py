# calculate (story 10.1, FR-35, FR-36): code turns a checked report request into exact numbers.
# The fixed clock: "now" is Mon 30 Nov 2026 00:00 in India, so "this week" is 30 Nov to 6 Dec.
import uuid
from datetime import timedelta

import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import HOUR, MON_10, NOW, book, fixed_clock, make_shop, owner_actor
from tests.integration.test_booking_requests import sql
from tests.integration.test_inbox_list import new_chat

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.assistant.report import Report, UnknownService, calculate
from app.modules.assistant.request import ReportRequest
from app.modules.business import service as business_service

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

DAY = timedelta(days=1)
THIS_WEEK, LAST_WEEK = {"kind": "this_week"}, {"kind": "last_week"}


def _report(business_id: uuid.UUID, **request) -> Report:
    with tenant_scope(business_id), Session(get_engine()) as session:
        clock = business_service.business_clock(session)
        return calculate(session, owner_actor(business_id), ReportRequest.model_validate(request), clock)


def _one(business_id: uuid.UUID, **request):
    """The report's one result (no comparison)."""
    [result] = _report(business_id, **request).results
    return result


def _add_service(owner, name: str, *, is_active: bool = True) -> uuid.UUID:
    body = {"name": name, "duration_minutes": 60, "price_paise": 100000, "is_active": is_active}
    response = owner.post("/api/v1/services", json=body)
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["service_id"])


def test_completed_jobs_count_and_value(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "completed")
    book(business_id, service_id, MON_10 + 2 * HOUR, "confirmed")
    book(business_id, service_id, MON_10 + 4 * HOUR, "cancelled")

    result = _one(business_id, topic="completed_jobs", period={"kind": "today"})

    assert (result.count, result.value_paise) == (1, 49900)
    assert result.lines == ()


def test_value_uses_the_price_of_each_booking(sign_up_owner):
    # The Price agreed for the job, not the Service's Price today.
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "completed", price_paise=30000)
    book(business_id, service_id, MON_10 + 2 * HOUR, "completed", price_paise=50050)

    assert _one(business_id, topic="completed_jobs").value_paise == 80050


def test_service_filter_counts_only_that_service(sign_up_owner):
    owner, business_id, fan = make_shop(sign_up_owner)
    ac = _add_service(owner, "AC service")
    book(business_id, fan, MON_10, "completed")
    book(business_id, ac, MON_10, "completed", price_paise=100000)

    report = _report(business_id, topic="completed_jobs", service_id=str(ac))

    assert (report.results[0].count, report.results[0].value_paise) == (1, 100000)
    assert report.service_name == "AC service"


def test_status_filter_counts_and_compares_only_that_status(sign_up_owner):
    # Regression (review of story 10.1): "cancelled more than last week?" compared ALL Bookings.
    # More Bookings this week (2, was 1), but fewer cancelled ones (0, was 1).
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "confirmed")
    book(business_id, service_id, MON_10 + 2 * HOUR, "completed")
    book(business_id, service_id, MON_10 - 7 * DAY, "cancelled")
    report = _report(
        business_id, topic="bookings_by_status", status="cancelled", period=THIS_WEEK, compare_to=LAST_WEEK
    )
    assert [result.count for result in report.results] == [0, 1]
    assert report.count_difference == -1
    assert [result.by_status for result in report.results] == [None, None]  # one status: no list of statuses


def test_status_filter_also_works_in_a_split(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "confirmed")
    book(business_id, service_id, MON_10 + 2 * HOUR, "cancelled")
    result = _one(business_id, topic="bookings_by_status", status="cancelled", split_by="service")
    assert [(line.label, line.count, line.by_status) for line in result.lines] == [("Fan repair", 1, None)]


def test_sunday_2330_in_india_is_last_week(sign_up_owner):
    # 23:30 on Sunday 29 Nov: half an hour before "now".
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, NOW - HOUR / 2, "completed")

    assert _one(business_id, topic="completed_jobs", period=THIS_WEEK).count == 0
    assert _one(business_id, topic="completed_jobs", period=LAST_WEEK).count == 1


def test_split_by_service_is_biggest_first_and_adds_up(sign_up_owner):
    owner, business_id, fan = make_shop(sign_up_owner)
    ac = _add_service(owner, "AC service")
    book(business_id, fan, MON_10, "completed")
    book(business_id, ac, MON_10, "completed", price_paise=100000)
    book(business_id, ac, MON_10 + 2 * HOUR, "completed", price_paise=100000)

    result = _one(business_id, topic="completed_jobs", split_by="service", period=THIS_WEEK)

    assert [(line.label, line.count, line.value_paise) for line in result.lines] == [
        ("AC service", 2, 200000),
        ("Fan repair", 1, 49900),
    ]
    assert sum(line.count for line in result.lines) == result.count
    assert sum(line.value_paise for line in result.lines) == result.value_paise


def test_split_lists_active_services_with_zero_but_not_unused_inactive_ones(sign_up_owner):
    owner, business_id, fan = make_shop(sign_up_owner)
    _add_service(owner, "AC service")
    _add_service(owner, "Old service", is_active=False)
    used_before = _add_service(owner, "Geyser repair", is_active=False)
    book(business_id, fan, MON_10, "completed")
    book(business_id, used_before, MON_10, "completed", price_paise=20000)

    result = _one(business_id, topic="completed_jobs", split_by="service")

    assert [(line.label, line.count) for line in result.lines] == [
        ("Fan repair", 1),
        ("Geyser repair", 1),
        ("AC service", 0),
    ]


def test_split_by_technician_keeps_a_deactivated_one_and_no_technician(sign_up_owner, invite_member):
    owner, business_id, service_id = make_shop(sign_up_owner)
    gone = invite_member(owner, ["technician"])
    idle = invite_member(owner, ["technician"])
    owner_email = owner.get("/api/v1/team").json()["members"][0]["email"]
    owner_id = owner_actor(business_id).membership_id
    book(business_id, service_id, MON_10, "completed", technician_id=gone.membership_id)
    book(business_id, service_id, MON_10 + 2 * HOUR, "cancelled", technician_id=gone.membership_id)
    book(business_id, service_id, MON_10, "confirmed", technician_id=owner_id)
    book(business_id, service_id, MON_10, "requested", expires_at=NOW + HOUR)
    sql("UPDATE memberships SET is_active = false WHERE id = :m", m=gone.membership_id)

    result = _one(business_id, topic="bookings_by_status", split_by="technician")

    assert {line.label: line.by_status for line in result.lines} == {
        gone.email: {"completed": 1, "cancelled": 1},
        owner_email: {"confirmed": 1},
        None: {"requested": 1},
        idle.email: {},
    }
    assert result.lines[0].label == gone.email  # the biggest first
    assert sum(line.count for line in result.lines) == result.count == 4


def test_bookings_by_status_counts_an_overdue_request_as_expired(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "confirmed")
    book(business_id, service_id, MON_10, "requested", expires_at=NOW - HOUR)

    result = _one(business_id, topic="bookings_by_status", period=THIS_WEEK)

    assert (result.count, result.by_status) == (2, {"confirmed": 1, "expired": 1})
    assert result.value_paise is None  # only finished jobs have a value


def test_compare_gives_both_numbers_and_the_difference(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "completed")
    for days in (5, 6, 7):
        book(business_id, service_id, MON_10 - days * DAY, "completed")

    report = _report(business_id, topic="completed_jobs", period=THIS_WEEK, compare_to=LAST_WEEK)

    this_week, last_week = report.results
    assert (this_week.count, last_week.count) == (1, 3)
    assert (report.count_difference, report.value_difference_paise) == (-2, -99800)
    assert (this_week.finished, last_week.finished) == (False, True)


def test_waiting_requests_now_leave_out_overdue_ones(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "requested", expires_at=NOW + HOUR)
    book(business_id, service_id, MON_10, "requested", expires_at=NOW - HOUR)
    book(business_id, service_id, MON_10, "confirmed")

    result = _one(business_id, topic="waiting_requests")

    assert (result.count, result.dates) == (1, None)


def test_waiting_requests_in_a_period_use_the_slot_day(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "requested", expires_at=NOW + HOUR)
    book(business_id, service_id, MON_10 + DAY, "requested", expires_at=NOW + HOUR)

    assert _one(business_id, topic="waiting_requests", period={"kind": "tomorrow"}).count == 1


def test_new_conversations_in_a_period(sign_up_owner):
    _, business_id, _ = make_shop(sign_up_owner)
    for start in (NOW + HOUR, NOW - HOUR):  # Monday 01:00 and Sunday 23:00 in India
        # created_at comes from the database's REAL clock: move it.
        sql("UPDATE conversations SET created_at = :t WHERE id = :c", t=start, c=new_chat(business_id))

    assert _one(business_id, topic="new_conversations", period={"kind": "today"}).count == 1
    assert _one(business_id, topic="new_conversations").count == 2


def test_service_of_another_business_is_unknown(sign_up_owner):
    _, business_id, _ = make_shop(sign_up_owner)
    _, _, other_service = make_shop(sign_up_owner)

    with pytest.raises(UnknownService):
        _report(business_id, topic="completed_jobs", service_id=str(other_service))


def test_other_business_is_never_counted(sign_up_owner):
    _, business_id, _ = make_shop(sign_up_owner)
    _, other_business, other_service = make_shop(sign_up_owner)
    book(other_business, other_service, MON_10, "completed")
    new_chat(other_business)

    assert _one(business_id, topic="completed_jobs").count == 0
    assert _one(business_id, topic="new_conversations").count == 0
