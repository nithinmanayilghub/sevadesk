# Booking status (refactor after Epic 5; AD-9, AR-14, AR-15): THE rules for what a Booking IS
# right now, and what a person MAY DO to it. One file, so a rule changes in one place.
# - is_live: the SQL form of "this Booking holds its Slot", for counts (Slot list, recount).
# - status_of: the Python form, for screens: the effective state, and the allowed actions.
#   A test (tests/integration/test_booking_status.py) proves the two forms agree.
# - MOVES: each action's from-state, to-state, and the Permission it needs. The guarded UPDATE
#   (service._move_state, and service._settle for requests) and the buttons a person sees
#   both read this one table.
#
# "Expired" is worked out on read, from expires_at: a request past its expires_at is expired at
# once, even before the hourly sweep (expiry.py, Story 6.9) writes state = 'expired'.
# - is_expired: the SQL form of "overdue, not written down yet", for the sweep and the badge.
#
# Job Progress (Story 9.2, FR-33) is NOT a Booking state. The state says "does this Booking hold
# its Slot?"; the progress says "how far is the Technician?". The Booking stays confirmed until
# it is done, and the progress is worked out on read, from the saved step times.
# - job_progress, step_saved, possible_steps, why_no_step: THE rules for the steps on the Jobs page.
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import ColumnElement, and_, or_

from app.modules.accounts.schemas import Permission
from app.modules.bookings.models import Booking, BookingState

# What a person may do to a Booking by hand. Story 6.8 added confirm, change and decline.
BookingAction = Literal["cancel", "complete", "confirm", "change", "decline"]

# How far a confirmed job is, and what its Technician may tap (Story 9.2).
JobProgress = Literal["not_started", "on_the_way", "started"]
JobStep = Literal["on_the_way", "started", "done"]

# The steps still ahead at each progress. A step can be skipped, but never undone.
STEPS_AHEAD: dict[JobProgress, tuple[JobStep, ...]] = {
    "not_started": ("on_the_way", "started", "done"),
    "on_the_way": ("started", "done"),
    "started": ("done",),
}

# The effective states that hold a Slot.
LIVE_STATES: tuple[BookingState, ...] = ("requested", "confirmed")


@dataclass(frozen=True)
class Move:
    """One action: from which state, to which state, and who may do it (FR-10)."""

    from_state: BookingState
    to_state: BookingState
    permission: Permission


MOVES: dict[BookingAction, Move] = {
    "cancel": Move("confirmed", "cancelled", Permission.USE_INBOX_AND_BOOKINGS),
    "complete": Move("confirmed", "completed", Permission.USE_INBOX_AND_BOOKINGS),
    # Story 6.8: Staff act on a Booking Request. "change" = a new Slot (or Technician), then
    # confirmed. These carry extra data, so each has its own function (service.confirm_request,
    # change_request, decline_request), but they read their states and Permission from here.
    "confirm": Move("requested", "confirmed", Permission.USE_INBOX_AND_BOOKINGS),
    "change": Move("requested", "confirmed", Permission.USE_INBOX_AND_BOOKINGS),
    "decline": Move("requested", "declined", Permission.USE_INBOX_AND_BOOKINGS),
}


@dataclass(frozen=True)
class BookingStatus:
    """What a Booking is right now, and what THIS person may do to it."""

    state: BookingState
    actions: tuple[BookingAction, ...]


def is_live(now: datetime) -> ColumnElement[bool]:
    """THE SQL rule for "this Booking holds its Slot" (AD-9, AR-14). Every count must use it.

    Live = confirmed, or a request that has not expired yet. Declined, expired, completed and
    cancelled Bookings never count.
    """
    return or_(
        Booking.state == "confirmed",
        and_(Booking.state == "requested", Booking.expires_at > now),
    )


def is_expired(now: datetime) -> ColumnElement[bool]:
    """THE SQL rule for "this request is overdue but its row still says 'requested'" (AR-14).

    The SQL twin of status_of's expired rule below. The sweep (expiry.py) writes these rows
    down as 'expired'; the Inbox badge reads them. A test proves the two forms agree.
    """
    return and_(Booking.state == "requested", Booking.expires_at <= now)


def status_of(row: Booking, now: datetime, permissions: Collection[Permission]) -> BookingStatus:
    """The effective state of one Booking at `now`, and the actions these permissions allow."""
    state: BookingState = row.state
    # The database says every request has an expiry (request_has_expiry), so the None check
    # is only for the type checker.
    if state == "requested" and row.expires_at is not None and row.expires_at <= now:
        state = "expired"
    actions = tuple(
        action for action, move in MOVES.items() if move.from_state == state and move.permission in permissions
    )
    return BookingStatus(state=state, actions=actions)


def job_progress(row: Booking) -> JobProgress:
    """How far the job is. The latest step wins, so a skipped "On the way" does not matter."""
    if row.started_at is not None:
        return "started"
    if row.on_the_way_at is not None:
        return "on_the_way"
    return "not_started"


def step_saved(row: Booking, step: JobStep) -> bool:
    """Did this step happen already? Then the same tap again must change nothing.

    "done" reads the state, not completed_at: a Booking from before Story 9.2 has no time."""
    if step == "done":
        return row.state == "completed"
    saved_at = row.on_the_way_at if step == "on_the_way" else row.started_at
    return saved_at is not None


def possible_steps(row: Booking, end_of_today: datetime) -> tuple[JobStep, ...]:
    """The steps the Technician may still tap: only on a confirmed job of today or earlier.

    end_of_today = 00:00 tomorrow on the Business clock (AR-5); the caller works it out."""
    if row.state != "confirmed" or row.starts_at >= end_of_today:
        return ()
    return STEPS_AHEAD[job_progress(row)]


def why_no_step(row: Booking, end_of_today: datetime) -> str:
    """Why possible_steps leaves a step out, in words for the Technician. A new rule there needs
    its words here. (A cancelled job is refused before this, with its own message.)"""
    if row.state == "completed":
        return "This job is already done."
    if row.starts_at >= end_of_today:
        return "You can update this job on its day."
    return "This job is already started."  # what is left: "On the way" after "Started"
