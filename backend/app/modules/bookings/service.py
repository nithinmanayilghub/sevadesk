# The bookings front door (AD-2). Other modules and routes call only these functions.
# - list_free_slots (story 5.1, FR-17): the free Slots of one Service for the next 7 days.
# - book_for_customer (story 5.2, FR-27): THE door for a confirmed Booking (AD-9). It owns the
#   lock order (AD-15): Role check, capacity lock, THEN the caller finds its Customer.
# - booking_options (story 5.2): what the booking form needs (Services, Technicians).
# - cancel_booking, complete_booking (story 5.3, FR-27): move a confirmed Booking to cancelled
#   or completed. Both use _move_state: one guarded UPDATE, so a second change is refused (AR-14).
#   Which state an action moves from and to, and who may do it, is in status.MOVES.
#
# Every Booking it returns carries its effective state and the actions the asker may take
# (status.status_of), so screens never work out the rules again.
# - delete_for_customer (Story 5.5, NFR-8): THE door for deleting a Customer's data. Like
#   book_for_customer: Role check, capacity lock, its own rows, THEN the caller's callback.
# - list_calendar (story 5.4, FR-26): the jobs of a day or a week. A Technician-only User gets
#   only their own (AR-7). The Customer facts come through the caller's callback, like above.
# - list_own_jobs (Story 9.1, FR-32): the Jobs page. Only the asker's own confirmed jobs, for
#   every Role. Same callback.
# - save_own_step (Story 9.2, FR-33): "On the way", "Started" or "Done" on the asker's own job.
#   The rules for the steps are in status.py. "Done" completes the Booking through _move_locked.
# - quote_price, current_quote, accept_quote (Story 6.5, AR-13): the Price quote in a chat.
#   Code makes it from the Service Price; only a chip tap accepts it. No Role check (the Agent
#   has no User), no capacity lock (a quote holds no Slot), no version bump (the chips travel
#   on the Agent reply, and that reply bumps).
# - create_request (Story 6.6, AR-14): a Slot chip tap saves a requested Booking. Capacity lock
#   first, then the caller's chat lock, then quote checks, anti-hoarding, and the recount.
#   free_slots_for_chat and chat_booking: what the Agent and the Chat Page read.
# - confirm_request, change_request, decline_request (Story 6.8, FR-25): Staff act on a Booking
#   Request. Each goes through _capacity_writer, then _settle: one guarded UPDATE that only a
#   live request passes (AR-14). inbox tells the Customer afterwards.
# - booking_totals (story 10.1, FR-35): counts and Price sums in groups, for the Owner Assistant.
#   Read only.
#
# Every capacity write (book, cancel, complete, a job step, delete) gets its repository from ONE private
# step, _capacity_writer: Role check, THEN the capacity lock. So the lock order is written
# once; a code guard test makes sure no write takes the lock any other way.
#
# How it gets its facts: the Service, the Working Hours and the Business clock (now + timezone)
# from business, the active
# Technicians from accounts (AR-7), and the live Bookings from its own repository. Then the
# pure function in slots.py does the math.
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from opentelemetry import trace
from sqlalchemy import ColumnElement
from sqlalchemy.orm import Session

from app.core.errors import AppError, FieldError, NotFound
from app.core.versions import mark_conversation_changed

# Import the modules, not the functions, so every call goes through <module>_service.<name>.
from app.modules.accounts import service as accounts_service
from app.modules.accounts.schemas import Actor, Permission
from app.modules.bookings.models import Booking, PriceQuote
from app.modules.bookings.repository import BookingRepository, QuoteRepository
from app.modules.bookings.schemas import (
    BookingBadge,
    BookingChoice,
    BookingFor,
    BookingOptionsOut,
    BookingOut,
    BookingRequestOut,
    BookingTotal,
    CalendarBooking,
    CalendarOut,
    CalendarView,
    ChatBooking,
    CustomerFacts,
    CustomerMove,
    FreeSlotsOut,
    JobOut,
    JobsOut,
    JobStepOut,
    QuoteOut,
    RequestChange,
    RequestChoice,
    RequestFor,
    SavedStep,
    SlotOut,
)

# Re-exported for other modules (AD-2: they may import only service.py and schemas.py): the
# date and time words, so the Agent and the chat lines say a Slot the same way (Story 6.8).
from app.modules.bookings.slots import MONTHS as MONTHS
from app.modules.bookings.slots import WEEKDAYS as WEEKDAYS
from app.modules.bookings.slots import clock_text as clock_text
from app.modules.bookings.slots import free_slots, window_days
from app.modules.bookings.slots import slot_text as slot_text
from app.modules.bookings.status import (
    MOVES,
    BookingAction,
    JobStep,
    job_progress,
    possible_steps,
    status_of,
    step_saved,
    why_no_step,
)
from app.modules.business import service as business_service
from app.modules.business.schemas import BusinessClock, ServiceOut


class SlotUnavailable(AppError):
    """409: this time is not free (any more). AD-9 names this error."""

    def __init__(self):
        super().__init__(
            code="slot_unavailable", message="This time is no longer free. Pick another time.", status_code=409
        )


class TechnicianBusy(AppError):
    """409: the shop has room, but the PICKED Technician already has a job then."""

    def __init__(self):
        super().__init__(
            code="technician_busy",
            message="This Technician already has a job at this time. Pick another Technician or time.",
            status_code=409,
        )


class BookingStateChanged(AppError):
    """409: this Booking is no longer in the state the action needs (someone changed it first,
    or a request expired), so it cannot move. The message names the state it is in now."""

    def __init__(self, current_state: str):
        super().__init__(
            code="booking_state_changed",
            message=f"This Booking is {current_state} now, so it can't be changed. Refresh to see the latest.",
            status_code=409,
        )


class JobStepRefused(AppError):
    """409: this step is not possible on this job now (Story 9.2). The message says why."""

    def __init__(self, message: str):
        super().__init__(code="job_step_refused", message=message, status_code=409)


class ServiceTurnedOff(AppError):
    """409: the request's Service was turned off after the request (Story 6.8). Change needs the
    Service's free Slots, so it cannot run; Confirm and Decline still can."""

    def __init__(self):
        super().__init__(
            code="service_turned_off",
            message="This Service is turned off. Confirm or decline instead.",
            status_code=409,
        )


def _technician_error(message: str) -> AppError:
    """A 422 on the Technician field, in the normal envelope, so the form shows it next to the picker."""
    return AppError(
        code="validation_error",
        message="Some fields need fixing.",
        status_code=422,
        fields=[FieldError(field="technician_membership_id", message=message)],
    )


def _free_slots(session: Session, service: ServiceOut, clock: BusinessClock) -> list[SlotOut]:
    """The free Slots of one Service, today and the next 6 days, on the Business clock.

    ONE code path for the Slot list AND the recount before a write (AD-9): a time is bookable
    exactly when the list would show it.
    """
    # "Today" is the Business's date: at 00:30 in India it is still yesterday in UTC (AR-5).
    days = window_days(clock.today)
    hours_by_day = business_service.open_hours(session, days)  # 2 queries for the whole window

    # One query for the whole window, from the first day's midnight to the day after the last.
    window_end = clock.midnight(days[-1] + timedelta(days=1))
    busy = BookingRepository(session).live_between(clock.midnight(days[0]), window_end, clock.now)

    return free_slots(
        hours_by_day=hours_by_day,
        duration=timedelta(minutes=service.duration_minutes),
        busy=busy,
        technician_count=len(accounts_service.active_technician_ids(session)),
        tz=clock.tz,
        now=clock.now,
    )


def list_free_slots(session: Session, actor: Actor, service_id: uuid.UUID) -> FreeSlotsOut:
    """The free Slots of one Service, today and the next 6 days, on the Business clock.

    Owner and Staff only (FR-10): a Technician-only User gets Forbidden (403).
    An unknown, deactivated, or other Business's Service gives NotFound (404).
    """
    accounts_service.require_roles(actor, Permission.USE_INBOX_AND_BOOKINGS)
    service = business_service.get_active_service(session, service_id)
    clock = business_service.business_clock(session)
    return FreeSlotsOut(timezone=clock.timezone, slots=_free_slots(session, service, clock))


def _choose_technician(session: Session, picked: uuid.UUID | None) -> uuid.UUID:
    """Who does the job. With one active Technician, nobody has to pick (UX-DR29)."""
    active = accounts_service.active_technician_ids(session)
    if not active:
        # A new booking cannot get here (with 0 Technicians no Slot is free). A Booking Request
        # made earlier can (Story 6.8): the team may have nobody active by the time Staff confirm.
        raise _technician_error("No active Technician. Add one in Team settings first.")
    if picked is None:
        if len(active) == 1:
            return active[0]
        # 2+ Technicians: we never guess who goes.
        raise _technician_error("Pick a Technician.")
    # A deactivated member, a non-Technician, or another Business's id: none is in this list.
    if picked not in active:
        raise _technician_error("Pick an active Technician.")
    return picked


def book_for_customer(
    session: Session, actor: Actor, choice: BookingChoice, find_customer: Callable[[], BookingFor]
) -> BookingOut:
    """Save a confirmed Booking in a free Slot (FR-27). The ONE door for it (AD-9).

    `find_customer` is the caller's own step: find or make the Customer (and say which chat, if
    any). bookings decides WHEN it runs, so no caller can get the lock order wrong (AD-15):
    1. Role check first (FR-10): a Technician-only User learns nothing and makes nothing.
    2. The capacity lock, before ANY read: two bookings of one Business now go in line.
    3. find_customer(): the caller's rows are read or written only now, under the lock. Two
       phone-ins with one new phone: the second waits at 2, then finds the first one's Customer.
    4. The Service must be active and ours (404 otherwise).
    5. The recount: the time must be one of the free Slots RIGHT NOW (else SlotUnavailable).
       It runs after the lock, so it sees every Booking committed by whoever held it before us.
    6. The Technician: chosen or checked, and not busy then (else 422 / TechnicianBusy).
    No commit here: the request owns the transaction (AD-15). The lock ends with it, and a
    refusal at 4-6 rolls back the Customer made at 3 too.
    """
    bookings = _capacity_writer(session, actor, Permission.USE_INBOX_AND_BOOKINGS)  # steps 1 and 2
    who = find_customer()
    return _create_confirmed(session, actor, bookings, choice, who)


def _capacity_writer(session: Session, actor: Actor, permission: Permission) -> BookingRepository:
    """The ONE way to get a repository for a capacity write (AD-9, AD-15).

    1. Role check first (FR-10): a refused User learns nothing and no lock is taken.
    2. The capacity lock, before ANY read: writes of one Business go in line. It is held until
       the request's transaction ends (commit or rollback).
    Every write (book, cancel, complete, delete; Epic 6 adds more) starts here, so the order is
    written once. A code guard (tests/unit/test_capacity_writer_guard.py) keeps it that way.
    """
    accounts_service.require_roles(actor, permission)
    return _locked_repository(session)


def _locked_repository(session: Session) -> BookingRepository:
    """A BookingRepository that holds the capacity lock. The ONLY place that takes it.

    Callers (a code guard checks this list): _capacity_writer, after the Role check; and
    link_customer_phone and create_request, which have no User to check."""
    bookings = BookingRepository(session)
    bookings.take_capacity_lock()
    return bookings


def link_customer_phone(session: Session, link: Callable[[], CustomerMove | None]) -> None:
    """The Agent saves a chat's phone (story 6.4). Same seam as book_for_customer (AD-15).

    For the Agent only: there is no User, so there is no Role check. The tenant comes from the
    Agent's job, which runs inside tenant_scope for the chat's Business.
    1. The capacity lock FIRST, like every flow that changes which Customer owns what. So a
       Customer delete, a phone-in, and this link take their locks in one order: no deadlock.
    2. link(): inbox saves the phone, or moves the chat to the Customer who has it already.
    3. On a move, the old Customer's Bookings move too (else they point at a deleted row).
    No commit here: the Agent's tool call owns the transaction (AR-4).
    No version bump: a Booking's slot, state, and Technician do not change (plan R12)."""
    bookings = _locked_repository(session)  # step 1
    move = link()  # step 2
    if move is not None:
        bookings.move_customer(move.from_customer_id, move.to_customer_id)  # step 3


def _record_write(session: Session, row: Booking, event: str, attributes: dict[str, str | bool]) -> None:
    """After a Booking row is written: bump its chat's version (AD-7), and add a trace note.

    A Booking on a chat changes what that chat's poll can show, so its version goes up. The
    bump happens only at commit (core/versions.py), so a write that is refused later never
    bumps. A phone-in Booking has no chat: nothing to bump.
    The trace note carries no ids, no name, no phone (AD-13).
    """
    if row.conversation_id is not None:
        mark_conversation_changed(session, row.conversation_id)
    trace.get_current_span().add_event(event, attributes)


def _create_confirmed(
    session: Session, actor: Actor, bookings: BookingRepository, choice: BookingChoice, who: BookingFor
) -> BookingOut:
    """Steps 4-6 and the insert. `bookings` comes from _capacity_writer, so the lock is held."""
    service = business_service.get_active_service(session, choice.service_id)
    clock = business_service.business_clock(session)

    # Aware datetimes compare by the real moment: 10:00+05:30 equals 04:30Z.
    free_starts = {slot.start for slot in _free_slots(session, service, clock)}
    if choice.starts_at not in free_starts:
        raise SlotUnavailable()

    starts_at = choice.starts_at.astimezone(UTC)
    ends_at = starts_at + timedelta(minutes=service.duration_minutes)
    technician_id = _choose_technician(session, choice.technician_membership_id)
    if bookings.technician_busy(technician_id, starts_at, ends_at):
        raise TechnicianBusy()

    row = bookings.add(
        Booking(
            state="confirmed",
            starts_at=starts_at,
            ends_at=ends_at,
            customer_id=who.customer_id,
            conversation_id=who.conversation_id,
            technician_membership_id=technician_id,
            service_id=service.service_id,
            # The Price is copied from the Service now: a later Price change leaves this job alone.
            price_paise=service.price_paise,
            expires_at=None,
            address=who.address,
            problem=who.problem,
        )
    )
    _record_write(
        session, row, "booking.created", {"state": row.state, "from_conversation": who.conversation_id is not None}
    )
    return _to_out(row, clock.now, actor)


def _to_out(row: Booking, now: datetime, actor: Actor) -> BookingOut:
    """The one place a Booking row becomes the shape other modules see, with its status."""
    status = status_of(row, now, accounts_service.permissions_for(actor.roles))
    return BookingOut(
        booking_id=row.id,
        state=status.state,
        actions=list(status.actions),
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        service_id=row.service_id,
        customer_id=row.customer_id,
        conversation_id=row.conversation_id,
        technician_membership_id=row.technician_membership_id,
        price_paise=row.price_paise,
    )


def cancel_booking(session: Session, actor: Actor, booking_id: uuid.UUID) -> BookingOut:
    """Cancel a confirmed Booking (FR-27). Its Slot is free again: is_live counts only live states."""
    return _move_state(session, actor, booking_id, "cancel")


def complete_booking(session: Session, actor: Actor, booking_id: uuid.UUID) -> BookingOut:
    """Mark a confirmed Booking as done (FR-27). inbox calls this, then tells the Customer."""
    return _move_state(session, actor, booking_id, "complete")


def _move_state(session: Session, actor: Actor, booking_id: uuid.UUID, action: BookingAction) -> BookingOut:
    """One action from status.MOVES: its from-state -> its to-state (AR-15).

    1. Role check first (FR-10), with the action's own Permission: a refused User learns
       nothing, not even "it exists".
    2. The capacity lock (AD-9): a cancel frees capacity, so it waits in line with bookings.
    3. ONE guarded UPDATE. If it changed 0 rows, we look at the row only to say why:
       missing (or another Business's) -> 404; any other state -> 409.
    No commit here: the request owns the transaction (AD-15).
    """
    move = MOVES[action]
    bookings = _capacity_writer(session, actor, move.permission)  # steps 1 and 2
    now = business_service.business_clock(session).now  # after the lock: the wait is not counted
    return _to_out(_move_locked(session, bookings, booking_id, action, now), now, actor)  # step 3


def _move_locked(
    session: Session, bookings: BookingRepository, booking_id: uuid.UUID, action: BookingAction, now: datetime
) -> Booking:
    """The guarded UPDATE of _move_state, for a caller that already holds the capacity lock.

    The ONE place that writes completed_at (Story 9.2), so every "done" saves its time."""
    move = MOVES[action]
    values = {"completed_at": now} if move.to_state == "completed" else None
    moved = bookings.move_state(booking_id, move.from_state, move.to_state, values)
    row = bookings.get_or_raise(booking_id)
    if not moved:
        session.refresh(row)  # the session may hold an older copy: name the state it has NOW
        raise BookingStateChanged(row.state)
    _record_write(session, row, "booking.state_changed", {"from": move.from_state, "to": move.to_state})
    return row


def count_for_customer(session: Session, customer_id: uuid.UUID) -> int:
    """How many Bookings a Customer delete would remove, for the Customer sheet (story 5.5).

    No actor and no Role check here: the caller (inbox.customer_details) has already checked
    MANAGE_CUSTOMER_DATA. No capacity lock: this only reads, it writes nothing.
    """
    return BookingRepository(session).count_for_customer(customer_id)


def delete_for_customer(
    session: Session, actor: Actor, customer_id: uuid.UUID, delete_own_rows: Callable[[], None]
) -> int:
    """Delete a Customer's Bookings, then let the caller delete its own rows (NFR-8, AR-11).

    The same seam as book_for_customer: bookings owns the lock order (AD-15), so no caller can
    get it wrong.
    1. Role check first (FR-10): only who may delete Customer data gets past here.
    2. The capacity lock, before ANY read: a booking from this Customer's chat cannot run now.
    3. Delete this Customer's Bookings (the tenant filter keeps other Businesses' rows safe).
       Bookings point at the Customer and the Conversations, so they must go first.
    4. delete_own_rows(): inbox deletes its rows (a 404 there rolls back step 3 too).
    No commit here: the request owns the transaction. Returns how many Bookings were deleted.
    """
    # No _record_write here: the chats go too (step 4), so there is no version to bump, and
    # inbox adds the trace note for the whole delete.
    bookings = _capacity_writer(session, actor, Permission.MANAGE_CUSTOMER_DATA)  # steps 1 and 2
    deleted = bookings.delete_where(Booking.customer_id == customer_id)
    delete_own_rows()
    return deleted


def _calendar_window(view: CalendarView, day: date) -> tuple[date, int]:
    """(first day, number of days) of a view. The week view runs Monday to Sunday."""
    if view == "day":
        return day, 1
    return day - timedelta(days=day.weekday()), 7  # weekday(): Monday = 0


def list_calendar(
    session: Session,
    actor: Actor,
    view: CalendarView,
    day: date | None,
    describe_customers: Callable[[set[uuid.UUID]], dict[uuid.UUID, CustomerFacts]],
) -> CalendarOut:
    """The jobs of one Calendar view (story 5.4, FR-26). `day` None = the Business's today.

    `describe_customers` is the caller's step: inbox owns Customers, and bookings never imports
    inbox. bookings decides WHEN it runs, so the order is always safe:
    1. Role check first (FR-10).
    2. The filter (AR-7): a Technician-only Actor gets only the jobs assigned to them.
    3. The window on the Business clock (AR-5): 00:00 local of the first day to 00:00 local
       of the day after the last. A job shows on the day it starts.
    4. The names: ONE query each for Services, Technicians, and (through the callback)
       Customers, with only the ids of the rows from step 2. So a Technician never gets the
       name or phone of a job that is not theirs.
    Read only: no lock, no commit, no trace event (and never a name or phone in a trace).
    """
    accounts_service.require_roles(actor, Permission.SEE_OWN_BOOKINGS)
    only_technician = accounts_service.assigned_bookings_filter(actor)

    clock = business_service.business_clock(session)
    day = day or clock.today  # the Business's date, not the server's
    first_day, days = _calendar_window(view, day)
    window_end = clock.midnight(first_day + timedelta(days=days))
    rows = BookingRepository(session).starting_between(clock.midnight(first_day), window_end, only_technician)

    services = business_service.service_names(session, {row.service_id for row in rows})
    technician_ids = {row.technician_membership_id for row in rows if row.technician_membership_id is not None}
    emails = accounts_service.member_emails(session, technician_ids)
    customers = describe_customers({row.customer_id for row in rows}) if rows else {}
    permissions = accounts_service.permissions_for(actor.roles)
    statuses = {row.id: status_of(row, clock.now, permissions) for row in rows}

    no_facts = CustomerFacts(name=None, phone=None)
    return CalendarOut(
        timezone=clock.timezone,
        day=day,
        start=first_day,
        days=days,
        bookings=[
            CalendarBooking(
                booking_id=row.id,
                state=statuses[row.id].state,
                actions=list(statuses[row.id].actions),
                starts_at=row.starts_at,
                ends_at=row.ends_at,
                price_paise=row.price_paise,
                service_name=services[row.service_id],  # the foreign key says it exists
                technician_email=emails.get(row.technician_membership_id),
                customer_name=customers.get(row.customer_id, no_facts).name,
                customer_phone=customers.get(row.customer_id, no_facts).phone,
                progress=job_progress(row),
            )
            for row in rows
        ],
    )


# How far ahead the Jobs page looks: today and the next 7 days (FR-32).
OWN_JOBS_DAYS_AHEAD = 7


def list_own_jobs(
    session: Session,
    actor: Actor,
    describe_customers: Callable[[set[uuid.UUID]], dict[uuid.UUID, CustomerFacts]],
) -> JobsOut:
    """The confirmed jobs assigned to the person who asks (Story 9.1, FR-32), earliest first.

    1. Role check first (FR-10). Every Role may see their own jobs.
    2. The filter is ALWAYS the Actor's own membership. Not assigned_bookings_filter: that one
       gives "no filter" for Owner and Staff, and this page is never the whole team's list.
    3. The window on the Business clock (AR-5): everything that starts before the end of the 7th
       day after today. No lower limit: an old job still confirmed is still work to do.
    4. The names, with only the ids of the rows from step 2 (see list_calendar).
    Read only: no lock, no commit, no trace event (and never a name, phone, address or problem
    in a trace).
    """
    accounts_service.require_roles(actor, Permission.SEE_OWN_BOOKINGS)

    clock = business_service.business_clock(session)
    # +1: the window ends at 00:00 AFTER the last day, so the last day is inside.
    window_end = clock.midnight(clock.today + timedelta(days=OWN_JOBS_DAYS_AHEAD + 1))
    end_of_today = clock.midnight(clock.today + timedelta(days=1))
    rows = BookingRepository(session).confirmed_jobs_before(actor.membership_id, window_end)

    services = business_service.service_names(session, {row.service_id for row in rows})
    customers = describe_customers({row.customer_id for row in rows}) if rows else {}
    no_facts = CustomerFacts(name=None, phone=None)
    return JobsOut(
        timezone=clock.timezone,
        jobs=[
            JobOut(
                booking_id=row.id,
                starts_at=row.starts_at,
                ends_at=row.ends_at,
                service_name=services[row.service_id],  # the foreign key says it exists
                price_paise=row.price_paise,
                customer_name=customers.get(row.customer_id, no_facts).name,
                customer_phone=customers.get(row.customer_id, no_facts).phone,
                address=row.address,
                problem=row.problem,
                progress=job_progress(row),
                steps=list(possible_steps(row, end_of_today)),
            )
            for row in rows
        ],
    )


def save_own_step(session: Session, actor: Actor, booking_id: uuid.UUID, step: JobStep) -> SavedStep:
    """One tap on the Jobs page (Story 9.2, FR-33): save the time of this step.

    The order is important; the first match answers:
    1. Role check, then the capacity lock (_capacity_writer): "Done" frees capacity, and one lock
       order for every write is simpler. Only then read the clock and the row.
    2. Not assigned to this User (for EVERY Role), or missing -> 404. First, so nobody can learn
       from a 409 that a job of someone else exists.
    3. Cancelled -> 409, so the Technician does not go there.
    4. This step is saved already (a double tap, a retry) -> success, nothing written.
    5. Not possible any more, or not today -> 409 that says why.
    6. ONE guarded UPDATE, the last net. No commit here: the request owns it (AD-15).
    The caller (inbox) tells the Customer when `written` is True (Story 9.3). That chat line also
    raises the chat's version, so a step needs no version bump of its own.
    """
    bookings = _capacity_writer(session, actor, Permission.UPDATE_OWN_JOBS)  # step 1
    clock = business_service.business_clock(session)
    end_of_today = clock.midnight(clock.today + timedelta(days=1))
    row = bookings.get(booking_id)
    if row is None or row.technician_membership_id != actor.membership_id:  # step 2
        raise NotFound()
    if row.state == "cancelled":  # step 3
        raise JobStepRefused("This booking was cancelled.")
    written = not step_saved(row, step)  # step 4
    if written:
        if step not in possible_steps(row, end_of_today):  # step 5
            raise JobStepRefused(why_no_step(row, end_of_today))
        if step == "done":  # step 6
            _move_locked(session, bookings, booking_id, "complete", clock.now)
        else:
            saved = bookings.save_step(booking_id, actor.membership_id, step, clock.now)
            session.refresh(row)  # the UPDATE ran in SQL: read the row as it is now
            if not saved:
                raise BookingStateChanged(row.state)
            trace.get_current_span().add_event("booking.step_saved", {"step": step})
    answer = JobStepOut(
        booking_id=row.id,
        state=row.state,
        progress=job_progress(row),
        steps=list(possible_steps(row, end_of_today)),
    )
    return SavedStep(answer, written, service_id=row.service_id, conversation_id=row.conversation_id)


def booking_options(session: Session, actor: Actor) -> BookingOptionsOut:
    """The booking form's facts: active Services and active Technicians. Owner and Staff only."""
    accounts_service.require_roles(actor, Permission.USE_INBOX_AND_BOOKINGS)
    return BookingOptionsOut(
        services=business_service.list_active_services(session),
        technicians=accounts_service.active_technicians(session),
    )


# ---------------------------------------------------------------- Price quotes (Story 6.5)
# How long a quote lasts. AR-24 lets each story fix its number. 24 hours covers "see the Price
# today, pick a time later today or tomorrow". A Booking Request (Story 6.6) has its own 12 h.
QUOTE_TTL = timedelta(hours=24)


def _quote_out(row: PriceQuote) -> QuoteOut:
    return QuoteOut(
        quote_id=row.id,
        service_id=row.service_id,
        price_paise=row.price_paise,
        expires_at=row.expires_at,
        accepted=row.accepted_at is not None,
    )


def quote_price(
    session: Session, conversation_id: uuid.UUID, service_id: uuid.UUID, since: datetime | None = None
) -> QuoteOut:
    """The open quote for this chat and Service. Makes one if there is none (AR-13).

    1. The Service must be active and ours: else NotFound. Checked every time, so a Service
       deactivated after a quote gets no Price chip.
    2. An unexpired quote for this chat and Service already exists: give it again. So a
       Customer who asks twice sees the same Price, and the table does not fill up.
       This check-then-insert is safe because only ONE Agent turn runs per chat at a time (the
       Redis lock in agent/reply.py). If that lock ever expired mid-turn, two turns could make two
       quotes; the older chip would then accept nothing, and the next turn shows the newest one.
    3. Else a new quote with the Service's Price NOW, open for QUOTE_TTL.
    No commit here: the Agent's short transaction owns it.
    since: the chat's booking round start (issue #125): a quote from an older round is not reused.
    """
    service = business_service.get_active_service(session, service_id)  # step 1
    now = business_service.business_clock(session).now
    quotes = QuoteRepository(session)
    row = quotes.newest_open(conversation_id, service_id, now, since)  # step 2
    if row is None:  # step 3
        row = quotes.add(
            PriceQuote(
                conversation_id=conversation_id,
                service_id=service.service_id,
                price_paise=service.price_paise,
                expires_at=now + QUOTE_TTL,
            )
        )
    return _quote_out(row)


def current_quote(
    session: Session, conversation_id: uuid.UUID, service_id: uuid.UUID, since: datetime | None = None
) -> QuoteOut | None:
    """The newest unexpired quote for this chat and Service, accepted or not. None if none.
    since: the chat's booking round start (issue #125): quotes from an older round do not count."""
    now = business_service.business_clock(session).now
    row = QuoteRepository(session).newest_open(conversation_id, service_id, now, since)
    return None if row is None else _quote_out(row)


def accept_quote(session: Session, conversation_id: uuid.UUID, quote_id: uuid.UUID) -> bool:
    """A chip tap accepts this quote (AR-13). True when it is accepted after this call.

    False for an expired quote, an unknown id, or another chat's quote. One guarded UPDATE
    (QuoteRepository.accept), so a double tap is safe. Only the chip-tap path calls this.
    """
    now = business_service.business_clock(session).now
    return QuoteRepository(session).accept(quote_id, conversation_id, now)


# ---------------------------------------------------------------- Booking Requests (Story 6.6)
# How long a request holds its Slot while the team decides (spec: 12 h).
REQUEST_TTL = timedelta(hours=12)
# Anti-hoarding (AR-14, AR-24: this story fixes the numbers). Counted inside the capacity lock,
# so two taps at once cannot both slip past. "Open" = requested and not expired.
MAX_OPEN_REQUESTS_PER_CHAT = 1
MAX_OPEN_REQUESTS_PER_VISITOR = 2  # one browser, across its chats
MAX_OPEN_REQUESTS_PER_IP = 10  # higher: Indian carriers put many phones behind one IP (CGNAT)

RequestLimit = Literal["chat", "visitor", "ip"]


class TooManyOpenRequests(AppError):
    """409: this chat, browser, or IP already holds its maximum of open requests (AR-14).

    limit says which one, for the Agent's log line. Never an id or an IP hash in it (AD-13)."""

    def __init__(self, limit: RequestLimit):
        super().__init__(
            code="too_many_open_requests",
            message="You already have open booking requests. The team will reply here.",
            status_code=409,
        )
        self.limit: RequestLimit = limit


def free_slots_for_chat(session: Session, service_id: uuid.UUID) -> list[SlotOut]:
    """The free Slots of one Service for the Agent's Slot chips (Story 6.6), earliest first.

    No Role check: the Agent has no User (like link_customer_phone). The SAME code path as the
    recount in create_request (_free_slots), so a chip shows exactly the times a tap can book.
    An inactive or unknown Service gives NotFound."""
    service = business_service.get_active_service(session, service_id)
    return _free_slots(session, service, business_service.business_clock(session))


def chat_booking(session: Session, conversation_id: uuid.UUID, since: datetime | None = None) -> ChatBooking | None:
    """The chat's newest Booking, or None (Stories 6.6, 6.9): for the Chat Page snapshot and the
    Agent's step (a live request = "sent").
    since: the chat's booking round start (issue #125): a Booking from an older round is left
    out, so a new job in the same chat starts from the collect step with no old Booking card.

    "Expired" is worked out on read (status_of), like everywhere else. expires_at is given only
    while the request is open: the page flips to the Expired copy by itself at that moment."""
    row = BookingRepository(session).newest_for_chat(conversation_id, since)
    if row is None:
        return None
    state = status_of(row, business_service.business_clock(session).now, ()).state
    expires_at = row.expires_at if state == "requested" else None
    return ChatBooking(state=state, expires_at=expires_at, progress=job_progress(row))


def create_request(session: Session, choice: RequestChoice, lock_chat: Callable[[], RequestFor]) -> BookingOut:
    """Save a Booking Request for a tapped Slot (Story 6.6, FR-16a, FR-18, AR-13, AR-14).

    The same seam as book_for_customer: bookings owns the lock order (AD-15), the caller gives
    its step as a callback. For the Agent's code only, so there is no Role check (no User).
    1. The capacity lock FIRST, before any read: requests and bookings of one Business go in line.
    2. lock_chat(): inbox locks the chat row and checks the Agent still has it (else ChatTaken).
       The chat row comes AFTER the capacity lock, the order a Customer delete uses too.
    3. The quote must be this chat's, accepted, and unexpired: else NotFound.
    4. A Booking from this quote already exists (a repeated tap): give it back. Checked before
       the recount, because its own Slot would look taken.
    5. Anti-hoarding: the chat, the browser, and the IP each below their limit of open requests.
    6. The recount: the time must be one of the free Slots RIGHT NOW (else SlotUnavailable).
    7. Save it: requested, no Technician yet, the Price from the QUOTE, open for REQUEST_TTL.
    No commit here: the Agent's short transaction owns it (AR-4)."""
    bookings = _locked_repository(session)  # step 1
    who = lock_chat()  # step 2
    now = business_service.business_clock(session).now
    quote = QuoteRepository(session).usable(choice.quote_id, who.conversation_id, now)  # step 3
    if quote is None:
        raise NotFound()
    existing = bookings.by_quote(quote.id)  # step 4
    if existing is not None:
        return _request_out(existing, now)
    _check_open_requests(bookings, who, now)  # step 5

    service = business_service.get_active_service(session, quote.service_id)  # step 6
    clock = business_service.business_clock(session)
    if choice.starts_at not in {slot.start for slot in _free_slots(session, service, clock)}:
        raise SlotUnavailable()

    starts_at = choice.starts_at.astimezone(UTC)  # step 7
    row = bookings.add(
        Booking(
            state="requested",
            starts_at=starts_at,
            ends_at=starts_at + timedelta(minutes=service.duration_minutes),
            customer_id=who.customer_id,
            conversation_id=who.conversation_id,
            technician_membership_id=None,  # Staff pick one when they confirm (Story 6.9)
            service_id=service.service_id,
            price_paise=quote.price_paise,  # what the Customer accepted, not today's Price
            expires_at=now + REQUEST_TTL,
            quote_id=quote.id,
            address=who.address,
            problem=who.problem,
            visitor_token_id=who.visitor_token_id,
            client_ip_hash=who.client_ip_hash,
        )
    )
    _record_write(session, row, "booking.requested", {"from_conversation": True})
    return _request_out(row, now)


def _check_open_requests(bookings: BookingRepository, who: RequestFor, now: datetime) -> None:
    """Step 5 of create_request. The caller holds the capacity lock, so the counts stay true."""
    limits: list[tuple[RequestLimit, ColumnElement[bool] | None, int]] = [
        ("chat", Booking.conversation_id == who.conversation_id, MAX_OPEN_REQUESTS_PER_CHAT),
        ("visitor", Booking.visitor_token_id == who.visitor_token_id, MAX_OPEN_REQUESTS_PER_VISITOR),
        # A chat saved before Story 6.6 has no IP hash: then only the other two limits apply.
        (
            "ip",
            None if who.client_ip_hash is None else Booking.client_ip_hash == who.client_ip_hash,
            MAX_OPEN_REQUESTS_PER_IP,
        ),
    ]
    for limit, where, maximum in limits:
        if where is not None and bookings.open_requests(now, where) >= maximum:
            raise TooManyOpenRequests(limit)


def _request_out(row: Booking, now: datetime) -> BookingOut:
    """A request as other modules see it. No User asked, so no actions."""
    status = status_of(row, now, ())
    return BookingOut(
        booking_id=row.id,
        state=status.state,
        actions=[],
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        service_id=row.service_id,
        customer_id=row.customer_id,
        conversation_id=row.conversation_id,
        technician_membership_id=row.technician_membership_id,
        price_paise=row.price_paise,
    )


# ---------------------------------------------------------------- Staff act on a request (Story 6.8)
# Confirm, Change and Decline (FR-25). Each is a capacity write: it starts at _capacity_writer
# (Role check, THEN the capacity lock), like every other write. The shared frame is _settle; each
# action only says what it checks and what it writes. No commit here: the route owns it (AD-15).

# What an action writes onto the request, worked out under the lock (its own checks run inside).
Decide = Callable[[BookingRepository, Booking, BusinessClock], dict[str, object]]


def confirm_request(
    session: Session, actor: Actor, booking_id: uuid.UUID, technician_id: uuid.UUID | None
) -> BookingOut:
    """Confirm a Booking Request at its own Slot (FR-25).

    With one active Technician, nobody picks: that one gets the job (UX-DR29). With 2+, the
    picked one must be active and free then (AR-14). The request already holds its Slot, so
    there is no Slot recount."""

    def decide(bookings: BookingRepository, row: Booking, clock: BusinessClock) -> dict[str, object]:
        return {"technician_membership_id": _assign(session, bookings, technician_id, row.starts_at, row.ends_at)}

    return _settle(session, actor, "confirm", booking_id, decide)


def change_request(session: Session, actor: Actor, booking_id: uuid.UUID, change: RequestChange) -> BookingOut:
    """Move a Booking Request to a new free Slot (and a Technician), then confirm it (FR-25).

    The recount uses the SAME Slot list Staff pick from (AD-9: a time is bookable exactly when the
    list shows it), so the request's own hold still counts. The Price stays the quote's."""

    def decide(bookings: BookingRepository, row: Booking, clock: BusinessClock) -> dict[str, object]:
        try:
            service = business_service.get_active_service(session, row.service_id)
        except NotFound:
            raise ServiceTurnedOff() from None  # the row exists: a 404 would mislead
        if change.starts_at not in {slot.start for slot in _free_slots(session, service, clock)}:
            raise SlotUnavailable()
        starts_at = change.starts_at.astimezone(UTC)
        ends_at = starts_at + timedelta(minutes=service.duration_minutes)
        technician_id = _assign(session, bookings, change.technician_membership_id, starts_at, ends_at)
        return {"starts_at": starts_at, "ends_at": ends_at, "technician_membership_id": technician_id}

    return _settle(session, actor, "change", booking_id, decide)


def decline_request(session: Session, actor: Actor, booking_id: uuid.UUID) -> BookingOut:
    """Decline a Booking Request (FR-25). Its Slot is free at once: is_live never counts declined.
    The reason is not stored here: inbox tells it to the Customer."""
    return _settle(session, actor, "decline", booking_id, lambda bookings, row, clock: {})


def _assign(
    session: Session, bookings: BookingRepository, picked: uuid.UUID | None, start: datetime, end: datetime
) -> uuid.UUID:
    """Who does the job: chosen or checked (_choose_technician), and not busy then."""
    technician_id = _choose_technician(session, picked)
    if bookings.technician_busy(technician_id, start, end):
        raise TechnicianBusy()
    return technician_id


def _settle(session: Session, actor: Actor, action: BookingAction, booking_id: uuid.UUID, decide: Decide) -> BookingOut:
    """The frame every request action shares (Story 6.8, AD-9, AR-14):

    1. Role check, then the capacity lock (_capacity_writer), with the action's own Permission.
    2. The request must be ours and live right now (_live_request_or_raise): else 404 / 409.
    3. decide(): the action's own checks and the values it writes (a Technician, a new Slot).
    4. ONE guarded UPDATE (settle_request): only a live request changes. The lock already makes
       a second User wait, so this is the last net; if it ever changes 0 rows, we say why.
    5. Bump the chat's version and add a trace note (_record_write), then the shape out."""
    move = MOVES[action]
    bookings = _capacity_writer(session, actor, move.permission)  # step 1
    clock = business_service.business_clock(session)
    row = _live_request_or_raise(bookings, booking_id, clock.now)  # step 2
    values = decide(bookings, row, clock)  # step 3
    changed = bookings.settle_request(booking_id, clock.now, {"state": move.to_state, **values})  # step 4
    session.refresh(row)  # the UPDATE ran in SQL: read the row as it is now
    if not changed:
        raise BookingStateChanged(status_of(row, clock.now, ()).state)
    _record_write(
        session, row, "booking.state_changed", {"from": move.from_state, "to": move.to_state, "action": action}
    )
    return _to_out(row, clock.now, actor)


def _live_request_or_raise(bookings: BookingRepository, booking_id: uuid.UUID, now: datetime) -> Booking:
    """The request to act on. Missing (or another Business's) -> 404. Not a LIVE request any more
    (confirmed, declined, or expired on read) -> 409 that names its state now."""
    row = bookings.get(booking_id)
    if row is None:
        raise NotFound()
    state = status_of(row, now, ()).state
    if state != "requested":
        raise BookingStateChanged(state)
    return row


def open_request_for_chat(session: Session, actor: Actor, conversation_id: uuid.UUID) -> BookingRequestOut | None:
    """The chat's open Booking Request for the card (Story 6.8, UX-DR10), or None.

    Role check first (Owner and Staff). Read only: no lock. The caller (inbox) has already
    checked that the chat is this Business's (404 otherwise)."""
    accounts_service.require_roles(actor, Permission.USE_INBOX_AND_BOOKINGS)
    clock = business_service.business_clock(session)
    row = BookingRepository(session).open_request_for_chat(conversation_id, clock.now)
    if row is None:
        return None
    return _request_cards(session, actor, clock, [row])[0]


def waiting_requests(session: Session, actor: Actor) -> list[BookingRequestOut]:
    """Every LIVE Booking Request of the Business, soonest expiry first (Story 8.1, FR-18a).

    For the Dashboard: Owner and Staff only. Read only: no lock. Live = the same rule as the
    chat's card (requested AND not expired yet), so a request the sweep has not reached yet
    but whose time is up never shows."""
    accounts_service.require_roles(actor, Permission.SEE_DASHBOARD)
    clock = business_service.business_clock(session)
    return _request_cards(session, actor, clock, BookingRepository(session).live_requests(clock.now))


def _request_cards(
    session: Session, actor: Actor, clock: BusinessClock, rows: list[Booking]
) -> list[BookingRequestOut]:
    """The card facts of these requests. ONE query for the Service names and ONE for the
    Technicians, however many rows (no query per row)."""
    if not rows:
        return []
    # service_names includes Services turned off since; the foreign key says each exists.
    services = business_service.service_names(session, {row.service_id for row in rows})
    technicians = accounts_service.active_technicians(session)
    permissions = accounts_service.permissions_for(actor.roles)
    cards = []
    for row in rows:
        # The database says every request has an expiry (request_has_expiry): only for the type checker.
        assert row.expires_at is not None
        cards.append(
            BookingRequestOut(
                booking_id=row.id,
                customer_id=row.customer_id,
                conversation_id=row.conversation_id,
                service_id=row.service_id,
                service_name=services[row.service_id],
                price_paise=row.price_paise,
                starts_at=row.starts_at,
                ends_at=row.ends_at,
                expires_at=row.expires_at,
                address=row.address,
                timezone=clock.timezone,
                actions=list(status_of(row, clock.now, permissions).actions),
                technicians=technicians,
            )
        )
    return cards


# The states that count as "confirmed this week" on the Dashboard (Story 8.1): a completed job
# was confirmed first. A cancelled one, a request, or a declined one was not.
CONFIRMED_STATES = ("confirmed", "completed")


def jobs_to_do(jobs: list[CalendarBooking]) -> list[CalendarBooking]:
    """The jobs still to do (Story 8.1, the Dashboard's "Today"): confirmed only, in the same
    order. A completed job is done; a request is not a job yet. bookings owns this rule."""
    return [job for job in jobs if job.state == "confirmed"]


def count_confirmed_starting_between(session: Session, actor: Actor, start: datetime, end: datetime) -> int:
    """How many confirmed (or completed) jobs START in [start, end) (Story 8.1, FR-28).
    The caller works out the window on the Business clock. Owner and Staff only."""
    accounts_service.require_roles(actor, Permission.SEE_DASHBOARD)
    return BookingRepository(session).count_starting_between(start, end, CONFIRMED_STATES)


def booking_totals(
    session: Session, actor: Actor, now: datetime, start: datetime | None, end: datetime | None
) -> list[BookingTotal]:
    """The Business's Bookings that START in [start, end), counted by effective state, Service and
    Technician (story 10.1, FR-35). None = no limit on that side. Owner only.

    now and the window come from the caller: one question reads the Business clock once, and
    every number in its answer uses that same moment."""
    accounts_service.require_roles(actor, Permission.ASK_ABOUT_BUSINESS)
    return BookingRepository(session).totals(now, start, end)


def chat_request_badges(session: Session, conversation_ids: set[uuid.UUID]) -> dict[uuid.UUID, BookingBadge]:
    """The Inbox row's Booking pill per chat (Stories 6.8, 6.9; AD-10: derived, never stored):
    "requested" (an open request) or "expired" (the newest Booking expired). A chat with
    neither is not in the dict. No Role check: the caller (inbox.list_inbox) checked it."""
    if not conversation_ids:
        return {}
    now = business_service.business_clock(session).now
    return BookingRepository(session).chat_badges(conversation_ids, now)


# ---------------------------------------------------------------- the demo reset (story 8.2)


def delete_business_rows(session: Session) -> None:
    """Delete ALL of the current Business's bookings rows (the demo reset). No commit here.

    Call it before these modules: bookings point at inbox, accounts and business rows.
    Bookings before quotes: a Booking points at the quote it came from."""
    BookingRepository(session).delete_where()
    QuoteRepository(session).delete_where()
