# The shapes (DTOs) that the bookings front door gives to routes and other modules (AD-2).
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError

from app.modules.accounts.schemas import TechnicianOut
from app.modules.bookings.models import BookingState
from app.modules.bookings.status import BookingAction, JobProgress, JobStep
from app.modules.business.schemas import ServiceOut


@dataclass(frozen=True)
class BookingTotal:
    """One group of Bookings (story 10.1, FR-35): the same state, Service and Technician.

    state is the EFFECTIVE state: an overdue request counts as "expired" (status.is_expired).
    """

    state: BookingState
    service_id: uuid.UUID
    technician_membership_id: uuid.UUID | None  # None = no Technician (e.g. a request)
    count: int
    price_paise: int  # the Prices of the group added up, in whole paise


class SlotOut(BaseModel):
    """One free time for one Service. Both moments are in UTC; show them in `timezone`."""

    start: datetime
    end: datetime


class FreeSlotsOut(BaseModel):
    timezone: str  # the Business timezone, e.g. "Asia/Kolkata": show Slots in it (UX-DR4)
    slots: list[SlotOut]  # earliest first


class BookingChoice(BaseModel):
    """What the person picked on the booking form: the Service, the time, maybe a Technician.

    The HTTP bodies in inbox (ConversationBookingIn, PhoneBookingIn) extend this class, so the
    rules and the messages live here once.
    """

    service_id: uuid.UUID
    starts_at: AwareDatetime  # a moment WITH a timezone: we never guess one (AR-5)
    technician_membership_id: uuid.UUID | None = None  # None = "the only Technician"

    # "Book" tapped before a pick sends "" (or null). Say what to pick, in plain words, instead
    # of Pydantic's own text ("Input should be a valid UUID, ..."). mode="before": this runs
    # before Pydantic tries to read the value as a UUID or a datetime.
    @field_validator("service_id", mode="before")
    @classmethod
    def service_picked(cls, value: object) -> object:
        if value is None or value == "":
            raise PydanticCustomError("service_missing", "Pick a service.")
        return value

    @field_validator("starts_at", mode="before")
    @classmethod
    def time_picked(cls, value: object) -> object:
        return _time_picked(value)


def _time_picked(value: object) -> object:
    """ "Pick a time." for an empty time, instead of Pydantic's own text. Shared by every body
    that carries a Slot time (BookingChoice, RequestChange), so the message lives once."""
    if value is None or value == "":
        raise PydanticCustomError("time_missing", "Pick a time.")
    return value


class RequestChange(BaseModel):
    """Staff move a Booking Request to a new Slot, maybe with a Technician, then confirm (Story 6.8).

    The Service and the Price stay the request's own: only the time and the person change."""

    starts_at: AwareDatetime  # a moment WITH a timezone (AR-5)
    technician_membership_id: uuid.UUID | None = None  # None = "the only Technician"

    @field_validator("starts_at", mode="before")
    @classmethod
    def time_picked(cls, value: object) -> object:
        return _time_picked(value)


@dataclass(frozen=True)
class BookingFor:
    """Who the job is for. The caller finds it in its callback, UNDER the capacity lock."""

    customer_id: uuid.UUID
    conversation_id: uuid.UUID | None = None  # None for a phone-in Booking (FR-27)
    # What the chat says about the job (Story 9.1). The Booking keeps its own copy.
    address: str | None = None
    problem: str | None = None


class RequestChoice(BaseModel):
    """What a Slot chip tap asks for (Story 6.6): book this time with this accepted quote.

    Both come from OUR saved chip and the chat's own quote, never from the browser (AR-13)."""

    quote_id: uuid.UUID
    starts_at: AwareDatetime


@dataclass(frozen=True)
class RequestFor:
    """Who asks for a Booking Request (Story 6.6). inbox fills it in its callback, UNDER the
    capacity lock, after it locked the chat and checked the Agent still has it (FR-21).

    visitor_token_id and client_ip_hash are only for the anti-hoarding counts (AR-14)."""

    customer_id: uuid.UUID
    conversation_id: uuid.UUID
    address: str | None
    problem: str | None  # what is wrong, in the Customer's words (Story 9.1)
    visitor_token_id: uuid.UUID
    client_ip_hash: str | None  # None for a chat saved before Story 6.6


class BookingOut(BaseModel):
    """One Booking, as routes and other modules see it."""

    booking_id: uuid.UUID
    state: BookingState  # the effective state (status.py): an unswept old request is "expired"
    actions: list[BookingAction]  # what the person who asked may do to it now
    starts_at: datetime  # UTC
    ends_at: datetime  # UTC
    service_id: uuid.UUID
    customer_id: uuid.UUID
    conversation_id: uuid.UUID | None
    technician_membership_id: uuid.UUID | None
    price_paise: int


@dataclass(frozen=True)
class CustomerFacts:
    """What the Calendar and the Jobs page show about a Customer. inbox owns Customers, so it gives these."""

    name: str | None
    phone: str | None


# The two Calendar views (story 5.4): one day, or Monday to Sunday.
CalendarView = Literal["day", "week"]


class CalendarBooking(BaseModel):
    """One job on the Calendar (story 5.4): the Booking plus the names a person needs to read it."""

    booking_id: uuid.UUID
    state: BookingState  # the effective state (status.py): an unswept old request is "expired"
    actions: list[BookingAction]  # what the person who asked may do to it now; the UI shows these
    starts_at: datetime  # UTC; show it in CalendarOut.timezone
    ends_at: datetime  # UTC
    price_paise: int
    service_name: str
    technician_email: str | None  # None only for a request (Epic 6) that has no Technician yet
    customer_name: str | None  # a chat Customer may have no name or phone yet
    customer_phone: str | None
    progress: JobProgress  # how far the job is (Story 9.3); it matters only while confirmed


class CalendarOut(BaseModel):
    """The days one Calendar view shows, and the jobs that START on them, earliest first."""

    timezone: str  # the Business timezone: draw every time in it (UX-DR4)
    day: date  # the asked-for day (or the Business today): Previous / Next move from it
    start: date  # the first day shown (a Monday in the week view)
    days: int  # 1 (day view) or 7 (week view)
    bookings: list[CalendarBooking]


class JobOut(BaseModel):
    """One job on the Jobs page (Story 9.1): all a Technician needs to go there and do it.

    None = nothing was saved; the page shows "Not given"."""

    booking_id: uuid.UUID
    starts_at: datetime  # UTC; show it in JobsOut.timezone
    ends_at: datetime  # UTC
    service_name: str
    price_paise: int  # the Price agreed for this job, not the Service's Price today
    customer_name: str | None
    customer_phone: str | None
    address: str | None  # the Booking's own copy, like problem
    problem: str | None
    progress: JobProgress  # how far it is (Story 9.2)
    steps: list[JobStep]  # what the Technician may tap now; empty before the job's day


class JobsOut(BaseModel):
    """The jobs assigned to the person who asked, earliest first."""

    timezone: str  # the Business timezone: draw every time in it (UX-DR4)
    jobs: list[JobOut]


class JobStepOut(BaseModel):
    """What the Jobs page draws after a tap (Story 9.2)."""

    booking_id: uuid.UUID
    state: BookingState  # "confirmed", or "completed" after Done: then the job leaves the list
    progress: JobProgress  # means something only while the state is confirmed
    steps: list[JobStep]  # the steps still possible


@dataclass(frozen=True)
class SavedStep:
    """What one tap did (Story 9.3). The page gets only `answer`; inbox reads the rest to tell
    the Customer."""

    answer: JobStepOut
    written: bool  # False for a repeated tap: nothing changed, so there is nothing to tell
    service_id: uuid.UUID
    conversation_id: uuid.UUID | None  # None for a phone-in Booking: no chat, nobody to tell


class BookingOptionsOut(BaseModel):
    """What the booking form needs before the Slots (story 5.2). The Slots come per Service."""

    services: list[ServiceOut]  # active only, oldest first
    # Active Technicians, oldest first. With exactly one, the form shows no picker (UX-DR29).
    technicians: list[TechnicianOut]


class CustomerMove(BaseModel):
    """A chat joined a known Customer (story 6.4): move every Booking of one to the other."""

    from_customer_id: uuid.UUID
    to_customer_id: uuid.UUID


class ChatBooking(BaseModel):
    """The chat's newest Booking, as the Chat Page snapshot needs it (Stories 6.6, 6.9)."""

    state: BookingState  # the effective state (status.py): an unswept old request is "expired"
    # Set ONLY while the request is open. The poll's "no change" path never reads Postgres, so
    # the Chat Page cannot learn the expiry from a poll: it flips by itself at this moment.
    expires_at: datetime | None
    # How far the job is (Story 9.3): for the Agent's code only. The Customer reads it in the chat.
    progress: JobProgress = Field(default="not_started", exclude=True)


# The Inbox row's Booking pill (Stories 6.8, 6.9): an open request, or the newest one expired.
BookingBadge = Literal["requested", "expired"]


class QuoteOut(BaseModel):
    """One Price quote in one chat (Story 6.5). The agent module builds the Price chip from it.

    It never goes to the model, and its id and Price never go into a log or trace (AR-13, AD-13).
    """

    quote_id: uuid.UUID
    service_id: uuid.UUID
    price_paise: int  # copied from the Service when the quote was made
    expires_at: datetime  # UTC; after this moment the quote is gone
    accepted: bool  # True only after a real chip tap


class BookingRequestOut(BaseModel):
    """One LIVE Booking Request, as the Booking Request card needs it (Story 6.8, UX-DR10).

    inbox adds the Customer's name, phone and problem (inbox owns Customers and chats)."""

    booking_id: uuid.UUID
    customer_id: uuid.UUID
    conversation_id: uuid.UUID | None  # the chat it came from (Story 8.1: the Dashboard opens it)
    service_id: uuid.UUID
    service_name: str  # also for a Service turned off since (it was on when the Customer asked)
    price_paise: int  # the Price the Customer accepted (the quote's), not today's
    starts_at: datetime  # UTC; show it in `timezone`
    ends_at: datetime  # UTC
    expires_at: datetime  # UTC; after it, the request holds nothing (the card's countdown)
    address: str | None
    timezone: str  # the Business timezone (UX-DR4)
    actions: list[BookingAction]  # what the person who asked may do: confirm, change, decline
    technicians: list[TechnicianOut]  # active ones, oldest first; with one, the UI shows no picker
