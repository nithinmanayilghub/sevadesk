# Tables owned by the bookings module (story 5.1, AR-1).
# - bookings: one job at one time for one Customer. A tenant table (AD-3).
#
# bookings never imports inbox (no import cycle). It keeps customer_id and conversation_id as
# plain ids. The DATABASE still checks them: every link is a composite foreign key
# (business_id, x_id), so a Booking in Business A can never point at a row of Business B.
#
# Booking states (AD-10): requested -> confirmed | declined | expired,
#                         confirmed -> completed | cancelled.
# Only bookings functions change the state (AD-9). Story 5.2 adds the first write (book_for_customer).
import uuid
from datetime import datetime
from typing import Literal, get_args

from sqlalchemy import CheckConstraint, DateTime, ForeignKeyConstraint, Index, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.repository import TenantModel

# The six states, written once: a type for the API shapes (the frontend gets the exact list),
# and a tuple for the database check below.
BookingState = Literal["requested", "confirmed", "declined", "expired", "completed", "cancelled"]
BOOKING_STATES: tuple[str, ...] = get_args(BookingState)
# These states always have a Technician. A request (Epic 6) gets one only when Staff confirm it.
STATES_WITH_TECHNICIAN = ("confirmed", "completed", "cancelled")


def _in(values: tuple[str, ...]) -> str:
    """SQL text for a list: ('a', 'b')."""
    return f"({', '.join(repr(value) for value in values)})"


class Booking(TenantModel):
    __tablename__ = "bookings"
    __table_args__ = (
        UniqueConstraint("business_id", "id"),  # the tenant-table rule (core/repository.py)
        ForeignKeyConstraint(["business_id", "customer_id"], ["customers.business_id", "customers.id"]),
        # A phone-in Booking has no Conversation. A NULL conversation_id skips this check.
        ForeignKeyConstraint(["business_id", "conversation_id"], ["conversations.business_id", "conversations.id"]),
        ForeignKeyConstraint(
            ["business_id", "technician_membership_id"], ["memberships.business_id", "memberships.id"]
        ),
        # Story 5.2: the Service this job is for, in the SAME Business. Services are never deleted
        # (only deactivated), so this link stays valid for old Bookings.
        ForeignKeyConstraint(["business_id", "service_id"], ["services.business_id", "services.id"]),
        # Story 6.6: a Booking Request points at the accepted quote it came from, and at the
        # browser that asked (for the anti-hoarding counts). Both in the SAME Business.
        ForeignKeyConstraint(["business_id", "quote_id"], ["price_quotes.business_id", "price_quotes.id"]),
        ForeignKeyConstraint(["business_id", "visitor_token_id"], ["visitor_tokens.business_id", "visitor_tokens.id"]),
        # One quote makes at most one Booking: a repeated Slot tap finds the first one (AR-14).
        UniqueConstraint("quote_id"),
        CheckConstraint(f"state IN {_in(BOOKING_STATES)}", name="state_valid"),
        CheckConstraint("ends_at > starts_at", name="ends_after_starts"),
        CheckConstraint("price_paise > 0", name="price_valid"),
        # "Live" is worked out from expires_at (AD-9): requested AND expires_at > now. With NULL,
        # "NULL > now" is never true, so the request would never hold its Slot (a double booking).
        CheckConstraint("state <> 'requested' OR expires_at IS NOT NULL", name="request_has_expiry"),
        CheckConstraint(
            f"state NOT IN {_in(STATES_WITH_TECHNICIAN)} OR technician_membership_id IS NOT NULL",
            name="technician_when_confirmed",
        ),
        # Slot math reads "this Business's Bookings in this time range".
        Index("ix_bookings_business_id_starts_at", "business_id", "starts_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    state: Mapped[str] = mapped_column(Text)
    # Moments in UTC (timestamptz, AR-5). Slot math turns them into Business-local times.
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    customer_id: Mapped[uuid.UUID]
    conversation_id: Mapped[uuid.UUID | None]
    technician_membership_id: Mapped[uuid.UUID | None]
    # Which Service (story 5.2). Its duration gave ends_at; its Price gave price_paise.
    service_id: Mapped[uuid.UUID]
    # The Price agreed for this job, in whole paise (AR-5). Kept here, so a later Price change
    # of the Service does not change old Bookings.
    price_paise: Mapped[int]
    # Only for requests: after this moment the request no longer holds its Slot (AD-9).
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # The job's own copy of what the chat said (Story 9.1): the chat can change later, and a second
    # booking in it clears its problem. NULL = nothing was saved (e.g. a phone-in Booking).
    # Both are personal data: never in a log or trace (AD-13).
    address: Mapped[str | None] = mapped_column(Text)
    problem: Mapped[str | None] = mapped_column(Text)
    # When each step of the job happened (Story 9.2). The Job Progress is worked out from these
    # (status.py), never stored. NULL = skipped, not done yet, or a Booking from before Story 9.2.
    on_the_way_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Story 6.6, only on a Booking Request (NULL on phone-in and team Bookings):
    quote_id: Mapped[uuid.UUID | None]  # the accepted Price quote; its Price is price_paise
    visitor_token_id: Mapped[uuid.UUID | None]  # the browser that asked
    client_ip_hash: Mapped[str | None] = mapped_column(Text)  # SHA-256 of its IP, never the IP


class PriceQuote(TenantModel):
    """One Price the Agent's code showed in one chat, for one Service (Story 6.5, AR-13).

    The Price is copied from the Service when the quote is made, so a later Price change does
    not change what the Customer saw. The quote ends at expires_at. Only a chip tap accepts it
    (accepted_at is set); no tool and no model text can.
    """

    __tablename__ = "price_quotes"
    __table_args__ = (
        UniqueConstraint("business_id", "id"),  # the tenant-table rule (core/repository.py)
        # ON DELETE CASCADE: a quote means nothing without its chat. So a Customer delete in
        # inbox removes the quotes too, and bookings never has to touch conversations.
        ForeignKeyConstraint(
            ["business_id", "conversation_id"],
            ["conversations.business_id", "conversations.id"],
            ondelete="CASCADE",
        ),
        # Services are never deleted (only deactivated), so this link stays valid.
        ForeignKeyConstraint(["business_id", "service_id"], ["services.business_id", "services.id"]),
        CheckConstraint("price_paise > 0", name="price_valid"),
        # Every read is "this chat's quotes".
        Index("ix_price_quotes_business_id_conversation_id", "business_id", "conversation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    conversation_id: Mapped[uuid.UUID]
    service_id: Mapped[uuid.UUID]
    price_paise: Mapped[int]  # whole paise (AR-5), copied from the Service
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # NULL = not accepted. Set once, by the guarded UPDATE in QuoteRepository.accept.
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
