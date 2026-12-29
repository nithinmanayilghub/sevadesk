# The Jobs page over HTTP: GET /api/v1/jobs (Story 9.1, FR-32) and
# POST /api/v1/jobs/{booking_id}/steps (Story 9.2, FR-33). The step rules: test_job_steps.py.
# inbox owns the route: it gives bookings.list_own_jobs its Customer lookup (name and phone).
# The shop and the fixed clock: see booking_helpers.py ("now" = Mon 30 Nov 2026 00:00 IST).
# Another Business's jobs: check_get_jobs and check_save_job_step in test_tenant_isolation.py.
import logging

import pytest
from tests.integration.booking_helpers import MON_10, fixed_clock, make_shop, owner_actor
from tests.integration.conftest import assert_not_found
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


def _step(client, booking_id: str, step: str):
    return client.post(f"{URL}/{booking_id}/steps", json={"step": step})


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

    booking_id = booked.json()["booking_id"]

    spans.finished()  # push out the spans of the setup, so clear() removes them too
    spans.clear()
    with caplog.at_level(logging.INFO):
        caplog.clear()
        response = owner.get(URL)
        step = _step(owner, booking_id, "on_the_way")
    assert step.status_code == 200, step.text

    secrets = ["Asha Rao", "9876543210", ADDRESS, "Fan noise"]
    # First: the test can see something. Without this, an empty log would also "pass".
    assert all(secret in response.text for secret in secrets)
    # vars(record), not only the message: our log values travel in extra={...}.
    logged = [str(vars(record)) for record in caplog.records]
    assert any(URL in line for line in logged)
    finished = spans.finished()
    traced = [f"{s.name} {dict(s.attributes)} {[(e.name, dict(e.attributes)) for e in s.events]}" for s in finished]
    assert any(URL in line for line in traced)
    for secret in secrets:
        assert not [line for line in logged + traced if secret in line]
    # The step's own note says which step it was, and nothing else.
    notes = [dict(e.attributes) for s in finished for e in s.events if e.name == "booking.step_saved"]
    assert notes == [{"step": "on_the_way"}]


# --- The steps (Story 9.2) --------------------------------------------------------------------


@pytest.fixture
def ravis_job(sign_up_owner, invite_member):
    """A job of today, assigned to a Technician-only member. (owner client, his client, booking_id)"""
    owner, _, service_id = make_shop(sign_up_owner)
    ravi = invite_member(owner, ["technician"])
    return owner, ravi.client, _phone_in(owner, service_id, "9123456789", ravi.membership_id)


def test_technician_moves_own_job_to_done(ravis_job):
    _, ravi, booking_id = ravis_job
    answers = [_step(ravi, booking_id, step) for step in ("on_the_way", "started", "done")]

    assert [answer.status_code for answer in answers] == [200, 200, 200]
    assert answers[0].json() == {
        "booking_id": booking_id,
        "state": "confirmed",
        "progress": "on_the_way",
        "steps": ["started", "done"],
    }
    assert answers[2].json()["state"] == "completed"
    assert ravi.get(URL).json()["jobs"] == []


@pytest.mark.isolation
def test_owner_cannot_step_a_technicians_job(ravis_job):
    # Behaviour: the Owner may complete this job on the Calendar, but it is not THEIR job.
    owner, ravi, booking_id = ravis_job
    assert_not_found(_step(owner, booking_id, "on_the_way"))
    assert ravi.get(URL).json()["jobs"][0]["progress"] == "not_started"


def test_step_on_a_cancelled_job_gives_409(ravis_job):
    owner, ravi, booking_id = ravis_job
    assert owner.post(f"/api/v1/bookings/{booking_id}/cancel").status_code == 200

    response = _step(ravi, booking_id, "started")

    assert response.status_code == 409
    error = response.json()["error"]
    assert (error["code"], error["message"]) == ("job_step_refused", "This booking was cancelled.")


def test_unknown_step_is_422(ravis_job):
    _, ravi, booking_id = ravis_job
    assert _step(ravi, booking_id, "undo").status_code == 422


def test_a_step_needs_a_log_in(client, ravis_job):
    assert _step(client, ravis_job[2], "started").status_code == 401


def test_technician_still_cannot_cancel_or_complete(ravis_job):
    # Behaviour: a step is not Calendar access. The sheet stays read-only, also for their own job.
    _, ravi, booking_id = ravis_job
    for action in ("cancel", "complete"):
        assert ravi.post(f"/api/v1/bookings/{booking_id}/{action}").status_code == 403
    [row] = ravi.get("/api/v1/calendar", params={"view": "day"}).json()["bookings"]
    assert (row["booking_id"], row["actions"]) == (booking_id, [])
