# The shapes (DTOs) that the bookings front door gives to routes and other modules (AD-2).
import uuid
from dataclasses import dataclass
from datetime import datetime

from pydantic import AwareDatetime, BaseModel, field_validator
from pydantic_core import PydanticCustomError

from app.modules.accounts.schemas import TechnicianOut
from app.modules.business.schemas import ServiceOut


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
        if value is None or value == "":
            raise PydanticCustomError("time_missing", "Pick a time.")
        return value


@dataclass(frozen=True)
class BookingFor:
    """Who the job is for. The caller finds it in its callback, UNDER the capacity lock."""

    customer_id: uuid.UUID
    conversation_id: uuid.UUID | None = None  # None for a phone-in Booking (FR-27)


class BookingOut(BaseModel):
    """One Booking, as routes and other modules see it."""

    booking_id: uuid.UUID
    state: str
    starts_at: datetime  # UTC
    ends_at: datetime  # UTC
    service_id: uuid.UUID
    customer_id: uuid.UUID
    conversation_id: uuid.UUID | None
    technician_membership_id: uuid.UUID | None
    price_paise: int


class BookingOptionsOut(BaseModel):
    """What the booking form needs before the Slots (story 5.2). The Slots come per Service."""

    services: list[ServiceOut]  # active only, oldest first
    # Active Technicians, oldest first. With exactly one, the form shows no picker (UX-DR29).
    technicians: list[TechnicianOut]
