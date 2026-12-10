# Confirm vs the expiry sweep on the SAME request (Story 6.9, AR-14): only one state change wins.
#
# The sweep takes no capacity lock (expiry.py says why). So the only thing that keeps the two
# apart is the guarded UPDATE: both write "WHERE state = 'requested'". Postgres makes the second
# UPDATE wait for the first one's row lock, then checks the WHERE again on the new row.
#
# How these tests prove the WAIT really happens (pattern: test_booking_race.py): the main thread
# does the first write and keeps its transaction open. The second party runs in a thread. After
# 1 s the thread must still be running (= blocked on the row lock). Then the main thread commits.
#
# The clock: monkeypatch changes it for the whole process. So the main thread acts FIRST, then
# the test moves the clock, then the thread starts. Each side has already read its own "now".
import threading
from datetime import timedelta

import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import MON_10, NOW, fixed_clock, make_shop, owner_actor  # noqa: F401
from tests.integration.test_booking_requests import ready_chat, request
from tests.integration.test_expiry_sweep import state_of
from tests.integration.test_price_quotes import move_clock

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.bookings import expiry
from app.modules.bookings import service as bookings_service
from app.modules.bookings.service import BookingStateChanged

pytestmark = pytest.mark.usefixtures("fixed_clock")

EXPIRES_AT = NOW + timedelta(hours=12)  # a request made at NOW (REQUEST_TTL)


def _open_request(sign_up_owner):
    """(business_id, booking_id) of one open request, made at NOW."""
    _, business_id, service_id = make_shop(sign_up_owner)
    chat, quote_id = ready_chat(business_id, service_id)
    return business_id, request(business_id, chat, quote_id, MON_10 + timedelta(days=1)).booking_id


def _in_thread(work, result: dict) -> threading.Thread:
    """Run work() in its own thread; keep its return value or its error for the asserts."""

    def run() -> None:
        try:
            result["value"] = work()
        except BaseException as error:  # noqa: BLE001 - checked by the asserts
            result["error"] = error

    thread = threading.Thread(target=run)
    thread.start()
    return thread


def test_confirm_holds_lock_sweep_waits_then_changes_nothing(sign_up_owner, monkeypatch):
    # Behaviour: Confirm locks the row first -> the sweep waits, then changes 0 rows; it stays confirmed.
    business_id, booking_id = _open_request(sign_up_owner)
    result: dict = {}

    with Session(get_engine()) as first, tenant_scope(business_id):
        first.begin()
        bookings_service.confirm_request(first, owner_actor(business_id), booking_id, None)  # not committed yet
        move_clock(monkeypatch, EXPIRES_AT + timedelta(minutes=1))  # the sweep now sees it as overdue
        thread = _in_thread(lambda: expiry.expire_business(business_id), result)
        thread.join(timeout=1)
        waited = thread.is_alive()  # still running = waiting for the Confirm's row lock
        first.commit()
    thread.join(timeout=10)

    assert not thread.is_alive(), "the sweep never finished"
    assert waited, "the sweep did not wait for the Confirm's row lock"
    assert result == {"value": 0}
    assert state_of(booking_id) == "confirmed"


def test_sweep_holds_lock_confirm_waits_then_gets_409(sign_up_owner, monkeypatch):
    # Behaviour: the sweep locks the row first -> Confirm waits, then gets 409 "expired"; it stays expired.
    business_id, booking_id = _open_request(sign_up_owner)
    result: dict = {}

    def confirm() -> None:
        # tenant_scope inside the thread: context variables do not cross threads.
        with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
            bookings_service.confirm_request(session, owner_actor(business_id), booking_id, None)

    move_clock(monkeypatch, EXPIRES_AT + timedelta(minutes=1))
    with Session(get_engine()) as first, tenant_scope(business_id):
        first.begin()
        assert expiry.expire_due_requests(first) == 1  # not committed yet: holds the row lock
        move_clock(monkeypatch, NOW)  # the Confirm sees a live request (its read is before the commit)
        thread = _in_thread(confirm, result)
        thread.join(timeout=1)
        waited = thread.is_alive()  # still running = waiting in the guarded UPDATE
        first.commit()
    thread.join(timeout=10)

    assert not thread.is_alive(), "the Confirm never finished"
    assert waited, "the Confirm did not wait for the sweep's row lock"
    assert isinstance(result.get("error"), BookingStateChanged), result
    assert "expired now" in result["error"].message
    assert state_of(booking_id) == "expired"
