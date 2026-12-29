# GET /api/v1/jobs (Story 9.1, FR-32): the Jobs page over HTTP.
# inbox owns the route: it gives bookings.list_own_jobs its Customer lookup (name and phone).
# The shop and the fixed clock: see booking_helpers.py ("now" = Mon 30 Nov 2026 00:00 IST).
# Another Business's jobs: check_get_jobs in test_tenant_isolation.py.
import logging

import pytest
from tests.integration.booking_helpers import MON_10, fixed_clock, make_shop, owner_actor
from tests.integration.test_booking_requests import ADDRESS, sql
from tests.integration.test_inbox_list import new_chat

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

URL = "/api/v1/jobs"


def _phone_in(owner, service_id, phone: str, technician_id) -> str:
    body = {
        "customer_name": "Asha",
        "customer_phone": phone,
        "service_id": str(service_id),
        "starts_at": MON_10.isoformat(),
        "technician_membership_id": str(technician_id),
    }
    response = owner.post("/api/v1/inbox/phone-bookings", json=body)
    assert response.status_code == 201, response.text
    return response.json()["booking_id"]


@pytest.mark.isolation
def test_technician_gets_own_job_only(sign_up_owner, invite_member):
    # Behaviour: two Technicians of one Business each get their own job. The other's job, and
    # its Customer's phone, never reach them (FR-11).
    owner, _, service_id = make_shop(sign_up_owner)
    first = invite_member(owner, ["technician"])
    second = invite_member(owner, ["technician"])
    firsts_job = _phone_in(owner, service_id, "9123456789", first.membership_id)
    seconds_job = _phone_in(owner, service_id, "9876543210", second.membership_id)

    response = first.client.get(URL)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["timezone"] == "Asia/Kolkata"
    assert [job["booking_id"] for job in body["jobs"]] == [firsts_job]
    assert body["jobs"][0]["customer_phone"] == "+919123456789"
    assert "9876543210" not in response.text
    assert [job["booking_id"] for job in second.client.get(URL).json()["jobs"]] == [seconds_job]


def test_owner_gets_only_their_own_job(sign_up_owner, invite_member):
    # Behaviour: over HTTP too, the Owner does not get the whole team's jobs.
    owner, business_id, service_id = make_shop(sign_up_owner)
    tech = invite_member(owner, ["technician"])
    owners_job = _phone_in(owner, service_id, "9876543210", owner_actor(business_id).membership_id)
    _phone_in(owner, service_id, "9123456789", tech.membership_id)

    assert [job["booking_id"] for job in owner.get(URL).json()["jobs"]] == [owners_job]


def test_jobs_need_a_log_in(client):
    assert client.get(URL).status_code == 401


def test_no_personal_data_in_logs_or_traces(sign_up_owner, spans, caplog):
    # Behaviour (NFR-8): the answer holds the name, phone, address and problem; our logs and
    # traces of this request hold none of them.
    owner, business_id, service_id = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    sql("UPDATE conversations SET address = :a, problem = 'Fan noise' WHERE id = :c", a=ADDRESS, c=chat)
    sql(
        "UPDATE customers SET name = 'Asha Rao', phone = '+919876543210'"
        " WHERE id = (SELECT customer_id FROM conversations WHERE id = :c)",
        c=chat,
    )
    booked = owner.post(
        f"/api/v1/inbox/conversations/{chat}/bookings",
        json={"service_id": str(service_id), "starts_at": MON_10.isoformat()},
    )
    assert booked.status_code == 201, booked.text

    spans.finished()  # push out the spans of the setup, so clear() removes them too
    spans.clear()
    with caplog.at_level(logging.INFO):
        caplog.clear()
        response = owner.get(URL)

    secrets = ["Asha Rao", "9876543210", ADDRESS, "Fan noise"]
    # First: the test can see something. Without this, an empty log would also "pass".
    assert all(secret in response.text for secret in secrets)
    # vars(record), not only the message: our log values travel in extra={...}.
    logged = [str(vars(record)) for record in caplog.records]
    assert any(URL in line for line in logged)
    traced = [
        f"{s.name} {dict(s.attributes)} {[(e.name, dict(e.attributes)) for e in s.events]}" for s in spans.finished()
    ]
    assert any(URL in line for line in traced)
    for secret in secrets:
        assert not [line for line in logged + traced if secret in line]
