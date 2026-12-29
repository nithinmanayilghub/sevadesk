# The steps of a job (Story 9.2, FR-33): bookings.save_own_step.
# - Only the assigned User may tap, for EVERY Role. Anyone else gets a 404, before any 409.
# - Each step saves its time once. A repeated tap is a success and changes nothing.
# - "On the way" and "Started" keep the Booking confirmed, so its Slot stays held.
# - Each write is a guarded UPDATE: of two equal taps at the same moment exactly one writes, and
#   of a cancel and a "Done" exactly one wins (AR-14).
#
# In most tests the shop has one member: the Owner, who is also the Technician. "Now" is
# Mon 30 Nov 2026 00:00 IST. In UTC that is still 29 Nov, so a "today" taken from the server's
# date fails these tests. Each _tap is one transaction, like a real request.
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import (
    HOUR,
    MON_10,
    NOW,
    TZ,
    book,
    fixed_clock,
    make_shop,
    member_actor,
    owner_actor,
)

from app.core.db import get_engine
from app.core.errors import NotFound
from app.core.tenancy import tenant_scope
from app.modules.accounts.schemas import Actor
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import Booking
from app.modules.bookings.repository import BookingRepository
from app.modules.bookings.schemas import JobStepOut
from app.modules.bookings.service import BookingStateChanged, JobStepRefused
from app.modules.bookings.status import JobStep
from app.modules.business import service as business_service

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

STEPS: list[JobStep] = ["on_the_way", "started", "done"]
TIME_OF: dict[JobStep, str] = {"on_the_way": "on_the_way_at", "started": "started_at", "done": "completed_at"}


def _tap(actor: Actor, booking_id: uuid.UUID, step: JobStep) -> JobStepOut:
    with Session(get_engine()) as session, session.begin(), tenant_scope(actor.business_id):
        return bookings_service.save_own_step(session, actor, booking_id, step).answer


def _move(actor: Actor, booking_id: uuid.UUID, move: Callable) -> None:
    """Cancel or complete from the Calendar."""
    with Session(get_engine()) as session, session.begin(), tenant_scope(actor.business_id):
        move(session, actor, booking_id)


def _row(business_id: uuid.UUID, booking_id: uuid.UUID) -> Booking:
    with Session(get_engine()) as session, tenant_scope(business_id):
        return session.get(Booking, booking_id)


def _facts(row: Booking) -> tuple:
    """Everything a step may change."""
    return (row.state, row.on_the_way_at, row.started_at, row.completed_at)


def _at(monkeypatch, moment: datetime) -> None:
    monkeypatch.setattr(business_service, "_now", lambda: moment)


@pytest.fixture
def job(sign_up_owner):
    """One confirmed job today at 10:00, assigned to the Owner. (actor, booking_id, service_id)"""
    _, business_id, service_id = make_shop(sign_up_owner)
    return owner_actor(business_id), book(business_id, service_id, MON_10, "confirmed"), service_id


def test_each_step_saves_its_time(job, monkeypatch):
    # Behaviour: three taps, one hour apart, save three times. Each answer says what is left.
    actor, booking_id, _ = job
    answers = []
    for hours, step in enumerate(STEPS):
        _at(monkeypatch, NOW + hours * HOUR)
        answers.append(_tap(actor, booking_id, step))

    row = _row(actor.business_id, booking_id)
    assert (row.on_the_way_at, row.started_at, row.completed_at) == (NOW, NOW + HOUR, NOW + 2 * HOUR)
    assert [(out.state, out.progress, out.steps) for out in answers[:2]] == [
        ("confirmed", "on_the_way", ["started", "done"]),
        ("confirmed", "started", ["done"]),
    ]
    assert (answers[2].booking_id, answers[2].state, answers[2].steps) == (booking_id, "completed", [])


@pytest.mark.parametrize("step", ["on_the_way", "started"])
def test_slot_stays_held(job, step):
    # Behaviour: a job in progress still holds its Slot (one Technician, so 10:00 is not free).
    actor, booking_id, service_id = job
    _tap(actor, booking_id, step)

    with Session(get_engine()) as session, tenant_scope(actor.business_id):
        slots = bookings_service.list_free_slots(session, actor, service_id).slots
    assert _row(actor.business_id, booking_id).state == "confirmed"
    assert slots and MON_10 not in {slot.start for slot in slots}


@pytest.mark.parametrize(
    ("step", "expected"),
    [("started", ("confirmed", None, NOW, None)), ("done", ("completed", None, None, NOW))],
)
def test_a_skipped_step_has_no_time(job, step, expected):
    actor, booking_id, _ = job
    _tap(actor, booking_id, step)
    assert _facts(_row(actor.business_id, booking_id)) == expected


def test_on_the_way_after_a_direct_start_is_refused(job):
    # Behaviour: no way back to a skipped step.
    actor, booking_id, _ = job
    _tap(actor, booking_id, "started")

    with pytest.raises(JobStepRefused) as refused:
        _tap(actor, booking_id, "on_the_way")

    assert (refused.value.status_code, refused.value.message) == (409, "This job is already started.")
    assert _row(actor.business_id, booking_id).on_the_way_at is None


@pytest.mark.parametrize("step", STEPS)
def test_a_repeated_tap_keeps_the_first_time(job, step, monkeypatch):
    # Behaviour: a double tap, or a retry on a slow network, is a success. The first time stays.
    actor, booking_id, _ = job
    first = _tap(actor, booking_id, step)

    _at(monkeypatch, NOW + HOUR)
    assert _tap(actor, booking_id, step) == first

    assert getattr(_row(actor.business_id, booking_id), TIME_OF[step]) == NOW


def test_a_late_on_the_way_retry_changes_nothing(job, monkeypatch):
    # Behaviour: "On the way" was saved, then "Started". The slow first tap arrives once more.
    actor, booking_id, _ = job
    _tap(actor, booking_id, "on_the_way")
    _at(monkeypatch, NOW + HOUR)
    _tap(actor, booking_id, "started")

    assert _tap(actor, booking_id, "on_the_way").progress == "started"
    assert _facts(_row(actor.business_id, booking_id)) == ("confirmed", NOW, NOW + HOUR, None)


def test_after_staff_completed_done_succeeds_and_started_is_refused(job, monkeypatch):
    # Behaviour: the team completed the job on the Calendar first. "Done" is already true.
    actor, booking_id, _ = job
    _move(actor, booking_id, bookings_service.complete_booking)
    _at(monkeypatch, NOW + HOUR)

    assert _tap(actor, booking_id, "done").state == "completed"
    with pytest.raises(JobStepRefused) as refused:
        _tap(actor, booking_id, "started")

    assert refused.value.message == "This job is already done."
    assert _facts(_row(actor.business_id, booking_id)) == ("completed", None, None, NOW)


@pytest.mark.parametrize("step", STEPS)
def test_a_step_on_a_cancelled_job_is_refused(job, step):
    # Behaviour: also for "On the way", which was saved before the cancel.
    actor, booking_id, _ = job
    _tap(actor, booking_id, "on_the_way")
    _move(actor, booking_id, bookings_service.cancel_booking)

    with pytest.raises(JobStepRefused) as refused:
        _tap(actor, booking_id, step)

    assert (refused.value.status_code, refused.value.message) == (409, "This booking was cancelled.")
    assert _facts(_row(actor.business_id, booking_id)) == ("cancelled", NOW, None, None)


def test_the_day_follows_the_business_clock(sign_up_owner):
    # Behaviour: today is Monday in India (still Sunday in UTC). Mon 23:30 works, Tue 00:00 does not.
    _, business_id, service_id = make_shop(sign_up_owner)
    actor = owner_actor(business_id)
    tonight = book(business_id, service_id, datetime(2026, 11, 30, 23, 30, tzinfo=TZ), "confirmed")
    tomorrow = book(business_id, service_id, datetime(2026, 12, 1, 0, 0, tzinfo=TZ), "confirmed")

    assert _tap(actor, tonight, "on_the_way").progress == "on_the_way"
    for step in STEPS:
        with pytest.raises(JobStepRefused) as refused:
            _tap(actor, tomorrow, step)
        assert (refused.value.status_code, refused.value.message) == (409, "You can update this job on its day.")
    assert _facts(_row(business_id, tomorrow)) == ("confirmed", None, None, None)


def test_an_older_job_can_be_updated(sign_up_owner):
    # Behaviour: a job from 9 days ago that nobody closed can still be marked Done.
    _, business_id, service_id = make_shop(sign_up_owner)
    old = book(business_id, service_id, MON_10 - timedelta(days=9), "confirmed")
    assert _tap(owner_actor(business_id), old, "done").state == "completed"


def test_a_job_of_someone_else_is_404(sign_up_owner, invite_member):
    # Behaviour: only the assigned User may tap. The Owner, Staff and another Technician get a 404
    # and change nothing. Also when the job is tomorrow's, cancelled or done: a 409 would tell them
    # that the job exists.
    client, business_id, service_id = make_shop(sign_up_owner)
    technician = invite_member(client, ["technician"]).membership_id
    askers = [
        owner_actor(business_id),
        member_actor(invite_member(client, ["staff"]).membership_id),
        member_actor(invite_member(client, ["technician"]).membership_id),
    ]
    jobs = [
        book(business_id, service_id, start, state, technician_id=technician)
        for start, state in [
            (MON_10, "confirmed"),
            (MON_10 + timedelta(days=1), "confirmed"),
            (MON_10, "cancelled"),
            (MON_10, "completed"),
        ]
    ]
    before = [_facts(_row(business_id, booking_id)) for booking_id in jobs]

    for asker in askers:
        for booking_id in [*jobs, uuid.uuid7()]:
            for step in STEPS:
                with pytest.raises(NotFound):
                    _tap(asker, booking_id, step)

    assert [_facts(_row(business_id, booking_id)) for booking_id in jobs] == before


# --- Two requests at the same moment ----------------------------------------------------------


def _while_first_is_open(business_id: uuid.UUID, first: Callable[[Session], object], second: Callable[[], object]):
    """Session 1 runs `first` and does not commit. A thread runs `second`: it must wait. Then
    session 1 commits and the thread finishes. Returns what `second` gave, or its error."""
    result: list = []

    def run() -> None:
        try:
            result.append(second())
        except Exception as error:  # noqa: BLE001 - the test reads the error
            result.append(error)

    with Session(get_engine()) as session, tenant_scope(business_id):
        session.begin()
        first(session)
        thread = threading.Thread(target=run)
        thread.start()
        thread.join(timeout=1)
        waited = thread.is_alive()
        session.commit()
    thread.join(timeout=10)
    assert not thread.is_alive(), "session 2 never finished"
    assert waited, "session 2 did not wait for session 1"
    return result[0]


def test_two_devices_start_at_once_one_time_is_saved(job, monkeypatch):
    # Behaviour: both taps are a success, and the first time stays.
    actor, booking_id, _ = job

    def first(session: Session) -> None:
        bookings_service.save_own_step(session, actor, booking_id, "started")
        _at(monkeypatch, NOW + HOUR)

    answer = _while_first_is_open(actor.business_id, first, lambda: _tap(actor, booking_id, "started"))

    assert isinstance(answer, JobStepOut), answer
    assert _row(actor.business_id, booking_id).started_at == NOW


def test_cancel_first_then_done_at_once(job):
    actor, booking_id, _ = job
    answer = _while_first_is_open(
        actor.business_id,
        lambda session: bookings_service.cancel_booking(session, actor, booking_id),
        lambda: _tap(actor, booking_id, "done"),
    )
    assert isinstance(answer, JobStepRefused), answer
    assert _facts(_row(actor.business_id, booking_id)) == ("cancelled", None, None, None)


def test_done_first_then_cancel_at_once(job):
    actor, booking_id, _ = job
    answer = _while_first_is_open(
        actor.business_id,
        lambda session: bookings_service.save_own_step(session, actor, booking_id, "done"),
        lambda: _move(actor, booking_id, bookings_service.cancel_booking),
    )
    assert isinstance(answer, BookingStateChanged), answer
    assert _facts(_row(actor.business_id, booking_id)) == ("completed", None, None, NOW)


def test_the_guarded_update_alone_lets_one_win(job):
    # Behaviour: even WITHOUT the capacity lock, "WHERE state = 'confirmed'" lets one win (AR-14).
    actor, booking_id, _ = job

    def complete() -> bool:
        with Session(get_engine()) as session, session.begin(), tenant_scope(actor.business_id):
            return BookingRepository(session).move_state(booking_id, "confirmed", "completed", {"completed_at": NOW})

    moved = _while_first_is_open(
        actor.business_id,
        lambda session: BookingRepository(session).move_state(booking_id, "confirmed", "cancelled"),
        complete,
    )
    assert moved is False
    assert _facts(_row(actor.business_id, booking_id)) == ("cancelled", None, None, None)


def test_save_step_guards_itself(job):
    # Behaviour: the UPDATE alone refuses a saved step, a step back, another Technician, and a
    # job that is not confirmed. The checks before it are for the clear messages.
    actor, booking_id, service_id = job
    cancelled = book(actor.business_id, service_id, MON_10, "cancelled")
    me = actor.membership_id

    with Session(get_engine()) as session, session.begin(), tenant_scope(actor.business_id):
        save = BookingRepository(session).save_step
        assert save(booking_id, uuid.uuid7(), "started", NOW) is False
        assert save(cancelled, me, "started", NOW) is False
        assert save(booking_id, me, "started", NOW) is True
        assert save(booking_id, me, "started", NOW + HOUR) is False
        assert save(booking_id, me, "on_the_way", NOW + HOUR) is False

    assert _facts(_row(actor.business_id, booking_id)) == ("confirmed", None, NOW, None)
    assert _facts(_row(actor.business_id, cancelled)) == ("cancelled", None, None, None)
