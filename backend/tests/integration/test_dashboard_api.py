# GET /api/v1/dashboard (story 8.1, FR-28): one snapshot of "today at a glance" for Owner and
# Staff. The fixed clock: "now" is Mon 30 Nov 2026 00:00 in India (= Sun 29 Nov 18:30 UTC).
import pytest
from tests.integration.booking_helpers import HOUR, MON_10, NOW, book, fixed_clock, make_shop
from tests.integration.test_booking_requests import sql
from tests.integration.test_inbox_list import new_chat, set_state

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

URL = "/api/v1/dashboard"
DAY = 24 * HOUR


def _ids(rows: list[dict], key: str = "booking_id") -> list[str]:
    return [row[key] for row in rows]


def test_dashboard_shows_today_at_a_glance(sign_up_owner):
    owner, business_id, service_id = make_shop(sign_up_owner)
    today_job = book(business_id, service_id, MON_10, "confirmed")
    book(business_id, service_id, MON_10 + 2 * HOUR, "cancelled")  # today, but not a job any more
    book(business_id, service_id, MON_10 + DAY, "confirmed")  # tomorrow: this week, not today
    waiting = book(business_id, service_id, MON_10 + 4 * HOUR, "requested", expires_at=NOW + HOUR)
    chat = new_chat(business_id)
    set_state(chat, "handoff")
    # created_at comes from the database's REAL clock, not the fixed one: move it into this week.
    sql("UPDATE conversations SET created_at = :t WHERE id = :c", t=NOW + HOUR, c=chat)

    response = owner.get(URL)

    assert response.status_code == 200, response.text
    body = response.json()
    assert _ids(body["jobs_today"]) == [str(today_job)]
    assert _ids(body["waiting_requests"]) == [str(waiting)]
    assert _ids(body["handoffs"], "conversation_id") == [str(chat)]
    assert body["new_chats_this_week"] == 1
    assert body["confirmed_bookings_this_week"] == 2
    assert body["timezone"] == "Asia/Kolkata"


def test_today_and_week_follow_business_clock(sign_up_owner):
    owner, business_id, service_id = make_shop(sign_up_owner)
    # Sun 29 Nov 23:00 in India: still Sunday 29 Nov in UTC too, but LAST week in India.
    book(business_id, service_id, MON_10 - 11 * HOUR, "confirmed")
    monday_9 = book(business_id, service_id, MON_10 - HOUR, "confirmed")

    body = owner.get(URL).json()

    assert body["today"] == "2026-11-30"  # UTC still says 29 Nov
    assert _ids(body["jobs_today"]) == [str(monday_9)]
    assert body["confirmed_bookings_this_week"] == 1


def test_jobs_today_carry_their_progress(sign_up_owner):
    # Story 9.3: the 5 s poll reads this, so the team sees each step without a reload.
    owner, business_id, service_id = make_shop(sign_up_owner)
    moving = book(business_id, service_id, MON_10, "confirmed")
    done = book(business_id, service_id, MON_10 + 2 * HOUR, "completed")
    sql("UPDATE bookings SET on_the_way_at = :t WHERE id IN (:a, :b)", t=NOW, a=moving, b=done)

    jobs = owner.get(URL).json()["jobs_today"]

    assert [(job["booking_id"], job["progress"]) for job in jobs] == [(str(moving), "on_the_way")]


def test_staff_sees_the_dashboard(sign_up_owner, invite_member):
    owner, _, _ = make_shop(sign_up_owner)
    staff = invite_member(owner, ["staff"])

    assert staff.client.get(URL).status_code == 200


def test_technician_only_is_forbidden(sign_up_owner, invite_member):
    owner, _, _ = make_shop(sign_up_owner)
    technician = invite_member(owner, ["technician"])

    response = technician.client.get(URL)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_no_revenue_in_the_dashboard(sign_up_owner):
    owner, _, _ = make_shop(sign_up_owner)

    assert set(owner.get(URL).json()) == {
        "timezone",
        "today",
        "jobs_today",
        "waiting_requests",
        "handoffs",
        "new_chats_this_week",
        "confirmed_bookings_this_week",
    }
