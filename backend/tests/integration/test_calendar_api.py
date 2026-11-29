# GET /api/v1/calendar (story 5.4, FR-26, AR-7): the Calendar over HTTP.
# inbox owns the route: it gives bookings.list_calendar its Customer lookup (name and phone).
# The shop and the fixed clock: see booking_helpers.py ("now" = Mon 30 Nov 2026 00:00 IST).
import pytest
from tests.integration.booking_helpers import MON_10, fixed_clock, make_shop, owner_actor

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

URL = "/api/v1/calendar"


def _phone_in(owner, service_id, phone: str, technician_id=None):
    body = {
        "customer_name": "Asha",
        "customer_phone": phone,
        "service_id": str(service_id),
        "starts_at": MON_10.isoformat(),
        "technician_membership_id": str(technician_id) if technician_id else None,
    }
    response = owner.post("/api/v1/inbox/phone-bookings", json=body)
    assert response.status_code == 201, response.text
    return response.json()["booking_id"]


def test_owner_gets_calendar(sign_up_owner):
    # Behaviour: the Owner's day view holds the job, with the Customer's name and phone.
    owner, _, service_id = make_shop(sign_up_owner)
    booking_id = _phone_in(owner, service_id, "9876543210")

    response = owner.get(URL, params={"view": "day", "day": "2026-11-30"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["start"], body["days"], body["timezone"]) == ("2026-11-30", 1, "Asia/Kolkata")
    [row] = body["bookings"]
    assert row["booking_id"] == booking_id
    assert (row["customer_name"], row["customer_phone"]) == ("Asha", "+919876543210")


def test_technician_only_never_gets_other_jobs(sign_up_owner, invite_member):
    # Behaviour: a Technician-only member gets only their own job. The Owner's job, and its
    # Customer's phone, never reach them (FR-26, AR-7).
    owner, business_id, service_id = make_shop(sign_up_owner)
    tech = invite_member(owner, ["technician"])
    owners_job = _phone_in(owner, service_id, "9876543210", owner_actor(business_id).membership_id)
    techs_job = _phone_in(owner, service_id, "9123456789", tech.membership_id)

    response = tech.client.get(URL, params={"view": "week", "day": "2026-11-30"})

    assert response.status_code == 200, response.text
    assert [row["booking_id"] for row in response.json()["bookings"]] == [techs_job]
    assert owners_job not in response.text
    assert "9876543210" not in response.text


def test_bad_view_is_422(sign_up_owner):
    owner, _, _ = make_shop(sign_up_owner)
    assert owner.get(URL, params={"view": "month"}).status_code == 422


def test_far_day_is_422(sign_up_owner):
    # Behaviour: a date far out of range is refused, never a crash in the date math.
    owner, _, _ = make_shop(sign_up_owner)
    assert owner.get(URL, params={"view": "week", "day": "0001-01-01"}).status_code == 422
