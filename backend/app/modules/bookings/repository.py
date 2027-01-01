# Database access for the bookings table (story 5.1). A tenant repository: the base adds
# "WHERE business_id = <current Business>" to every query (AD-3).
import uuid
from collections.abc import Collection
from datetime import datetime
from typing import Literal

from sqlalchemy import ColumnElement, and_, case, func, select
from sqlalchemy.orm import Session

from app.core.repository import TenantRepository
from app.core.tenancy import current_business_id, require_system_scope
from app.modules.bookings.models import Booking, PriceQuote
from app.modules.bookings.schemas import BookingBadge, BookingTotal
from app.modules.bookings.status import is_expired, is_live, status_of  # THE rules live in status.py

# The first number of the capacity lock's two-number key. Any fixed number works: it keeps our
# lock apart from any other advisory lock the app may take later (story 5.2, AD-9).
BOOKINGS_LOCK_NAMESPACE = 1001


def _open_request(now: datetime) -> ColumnElement[bool]:
    """An OPEN Booking Request: requested and not expired yet (AD-9: expiry is worked out on read).
    The anti-hoarding counts, the card and the badge all use this one rule."""
    return and_(Booking.state == "requested", Booking.expires_at > now)


class BookingRepository(TenantRepository[Booking]):
    model = Booking

    def take_capacity_lock(self) -> None:
        """Wait for, then hold, THIS Business's capacity lock until the transaction ends (AD-9).

        pg_advisory_xact_lock(namespace, key) is a lock on a pair of numbers, not on a row. A
        second transaction that asks for the same pair waits until the first commits or rolls
        back. Then its recount sees the first one's Booking.
        - The key is a hash of business_id: Businesses never wait for each other.
        - "xact" = transaction-level: Postgres releases it at commit or rollback by itself, so
          it can never leak (a session-level lock would stay held on a pooled connection).
        - Taking it twice in one transaction is fine: Postgres just counts it twice.
        Only bookings.service._capacity_writer calls this, after the Role check (a code guard
        test checks it), so every write takes the steps in the same order.
        """
        key = func.hashtext(str(current_business_id()))
        self.session.execute(select(func.pg_advisory_xact_lock(BOOKINGS_LOCK_NAMESPACE, key)))

    def move_state(
        self, booking_id: uuid.UUID, from_state: str, to_state: str, values: dict[str, object] | None = None
    ) -> bool:
        """Move ONE Booking from `from_state` to `to_state`. True if it moved (AR-14, AR-15).

        UPDATE bookings SET state = :to WHERE id = :id AND state = :from. If two requests run
        it at once, Postgres makes the second wait for the first one's row lock. Then it checks
        the WHERE again, sees the new state, and changes 0 rows. So only one of them wins.
        `values`: more columns to write in the SAME UPDATE, e.g. completed_at (Story 9.2).
        """
        # The dict stays inside the call: the state guard test reads it here.
        changed = self.update_where(
            {**(values or {}), "state": to_state}, Booking.id == booking_id, Booking.state == from_state
        )
        return changed == 1

    def save_step(
        self, booking_id: uuid.UUID, technician_id: uuid.UUID, step: Literal["on_the_way", "started"], now: datetime
    ) -> bool:
        """Save the time of one step (Story 9.2). True if it was saved. "Done" uses move_state.

        One guarded UPDATE, like move_state: only this Technician's confirmed job, only the first
        time (its column is still NULL), and never "On the way" after "Started".
        """
        column = Booking.on_the_way_at if step == "on_the_way" else Booking.started_at
        changed = self.update_where(
            {column.key: now},
            Booking.id == booking_id,
            Booking.technician_membership_id == technician_id,
            Booking.state == "confirmed",
            Booking.started_at.is_(None),
            column.is_(None),
        )
        return changed == 1

    def settle_request(self, booking_id: uuid.UUID, now: datetime, values: dict[str, object]) -> bool:
        """Write `values` onto ONE live Booking Request. True if it changed (Story 6.8, AR-14).

        UPDATE bookings SET ... WHERE id = :id AND state = 'requested' AND expires_at > :now.
        The same guard as move_state, plus the expiry: a request past expires_at is expired
        (worked out on read), even before the sweep writes it, so it can never be confirmed,
        changed or declined. A second User acting at once changes 0 rows and loses.
        """
        live = (Booking.id == booking_id, Booking.state == "requested", Booking.expires_at > now)
        return self.update_where(values, *live) == 1

    def expire_due(self, now: datetime) -> list[uuid.UUID | None]:
        """Write down every overdue request of THIS Business as 'expired' (Story 6.9, AR-14).
        Returns the chat id of each row it changed (None for a row without a chat).

        UPDATE bookings SET state = 'expired' WHERE state = 'requested' AND expires_at <= :now
        RETURNING conversation_id. The same guard as move_state: if Staff confirm a row at the
        same moment, Postgres makes one wait for the other's row lock, then checks the WHERE
        again. The row is no longer 'requested', so the second one changes 0 rows.
        """
        return self.update_returning({"state": "expired"}, Booking.conversation_id, is_expired(now))

    def count_for_customer(self, customer_id: uuid.UUID) -> int:
        """How many Bookings this Customer has, in ANY state (story 5.5).

        Every state counts: a Customer delete removes cancelled and completed Bookings too.
        Starts from _select(), so only this Business's rows count (the tenant filter, AD-3).
        """
        query = self._select().where(Booking.customer_id == customer_id)
        return self.session.scalar(query.with_only_columns(func.count(), maintain_column_froms=True))

    def move_customer(self, from_customer_id: uuid.UUID, to_customer_id: uuid.UUID) -> int:
        """Give every Booking of one Customer to another, in one UPDATE (story 6.4). Returns how
        many moved. Only for this Business's rows: update_where adds the tenant filter (AD-3)."""
        return self.update_where({"customer_id": to_customer_id}, Booking.customer_id == from_customer_id)

    def technician_busy(self, technician_id: uuid.UUID, start: datetime, end: datetime) -> bool:
        """True when this Technician already has a CONFIRMED job that overlaps [start, end) (AD-9).

        Half-open ranges, like the Slot math: a job ending at 11:00 does not clash with 11:00.
        """
        query = self._select().where(
            Booking.technician_membership_id == technician_id,
            Booking.state == "confirmed",
            Booking.starts_at < end,
            Booking.ends_at > start,
        )
        return self.session.scalars(query.limit(1)).first() is not None

    def starting_between(self, start: datetime, end: datetime, technician_id: uuid.UUID | None) -> list[Booking]:
        """Every Booking (any state) that STARTS in [start, end), earliest first (story 5.4).

        "Starts in", not "overlaps": each job then sits on exactly one Calendar day, and both
        bounds use the (business_id, starts_at) index. technician_id given -> only their jobs.
        """
        query = self._select().where(Booking.starts_at >= start, Booking.starts_at < end)
        if technician_id is not None:
            query = query.where(Booking.technician_membership_id == technician_id)
        return list(self.session.scalars(query.order_by(Booking.starts_at, Booking.id)))

    def confirmed_jobs_before(self, technician_id: uuid.UUID, end: datetime) -> list[Booking]:
        """This Technician's CONFIRMED jobs that start before `end`, earliest first (Story 9.1).

        No start limit on purpose: an old job that nobody completed is still work to do.
        """
        query = self._select().where(
            Booking.technician_membership_id == technician_id,
            Booking.state == "confirmed",
            Booking.starts_at < end,
        )
        return list(self.session.scalars(query.order_by(Booking.starts_at, Booking.id)))

    def by_quote(self, quote_id: uuid.UUID) -> Booking | None:
        """The Booking made from this quote, or None (Story 6.6). UNIQUE (quote_id): at most one."""
        return self.session.scalars(self._select().where(Booking.quote_id == quote_id)).first()

    def open_requests(self, now: datetime, where: ColumnElement[bool]) -> int:
        """How many OPEN requests match `where` (Story 6.6, anti-hoarding, AR-14).

        Open = state 'requested' and not expired yet. A confirmed job is no longer a request,
        and an expired one holds nothing, so neither counts."""
        query = self._select().where(_open_request(now), where)
        return self.session.scalar(query.with_only_columns(func.count(), maintain_column_froms=True))

    def open_request_for_chat(self, conversation_id: uuid.UUID, now: datetime) -> Booking | None:
        """The chat's OPEN request, or None (Story 6.8: the Booking Request card).

        Not "the chat's newest Booking": a job booked by hand later must not hide the request.
        At most one exists (MAX_OPEN_REQUESTS_PER_CHAT); newest first just in case."""
        query = self._select().where(_open_request(now), Booking.conversation_id == conversation_id)
        return self.session.scalars(query.order_by(Booking.id.desc()).limit(1)).first()

    def live_requests(self, now: datetime) -> list[Booking]:
        """Every OPEN request of the Business, soonest expiry first (Story 8.1: the Dashboard).
        The SAME rule as the card and the badge (_open_request)."""
        query = self._select().where(_open_request(now))
        return list(self.session.scalars(query.order_by(Booking.expires_at, Booking.id)))

    def count_starting_between(self, start: datetime, end: datetime, states: Collection[str]) -> int:
        """How many Bookings in these states START in [start, end) (Story 8.1: the week count)."""
        query = self._select().where(Booking.state.in_(states), Booking.starts_at >= start, Booking.starts_at < end)
        return self.session.scalar(query.with_only_columns(func.count(), maintain_column_froms=True))

    def totals(self, now: datetime, start: datetime | None, end: datetime | None) -> list[BookingTotal]:
        """Every Booking that STARTS in [start, end), counted in groups (story 10.1, FR-35).
        None = no limit on that side. One group = the same effective state, Service and Technician.
        """
        query = self._select()
        if start is not None:
            query = query.where(Booking.starts_at >= start)
        if end is not None:
            query = query.where(Booking.starts_at < end)
        # The state a person sees: an overdue request is "expired", also before the sweep writes it.
        # Made ONCE and used twice (SELECT and GROUP BY). Two copies would send their values as
        # different parameters, and Postgres would not see that they are the same expression.
        state = case((is_expired(now), "expired"), else_=Booking.state)
        groups = (state, Booking.service_id, Booking.technician_membership_id)
        query = query.with_only_columns(
            *groups, func.count(), func.sum(Booking.price_paise), maintain_column_froms=True
        ).group_by(*groups)
        return [BookingTotal(*row) for row in self.session.execute(query)]

    def chat_badges(self, conversation_ids: Collection[uuid.UUID], now: datetime) -> dict[uuid.UUID, BookingBadge]:
        """The Inbox pill of each of these chats (Stories 6.8, 6.9). At most two queries.

        1. "requested": the chat has an OPEN request. The SAME rule as the card (_open_request),
           so a badge and a card always agree. A later job on the chat does not hide it.
        2. "expired": for the other chats, the NEWEST Booking is expired (swept, or overdue and
           not swept yet: status_of works both out). Staff should follow up; a new request from
           the chat clears it.
        A chat with neither is left out."""
        query = self._select().where(_open_request(now), Booking.conversation_id.in_(conversation_ids))
        badges: dict[uuid.UUID, BookingBadge] = {
            chat: "requested" for chat in self.session.scalars(query.with_only_columns(Booking.conversation_id))
        }
        others = set(conversation_ids) - badges.keys()
        if others:
            # DISTINCT ON (conversation_id) keeps the first row per chat in this order: its newest.
            newest = (
                self._select()
                .where(Booking.conversation_id.in_(others))
                .distinct(Booking.conversation_id)
                .order_by(Booking.conversation_id, Booking.id.desc())
            )
            for row in self.session.scalars(newest):
                if status_of(row, now, ()).state == "expired":
                    badges[row.conversation_id] = "expired"
        return badges

    def newest_for_chat(self, conversation_id: uuid.UUID, since: datetime | None = None) -> Booking | None:
        """The chat's newest Booking, any state (Story 6.6). uuid7 ids grow with time.
        since: the chat's booking round start (issue #125); a Booking made before it is left out."""
        query = self._select().where(Booking.conversation_id == conversation_id)
        if since is not None:
            query = query.where(Booking.created_at > since)
        return self.session.scalars(query.order_by(Booking.id.desc()).limit(1)).first()

    def live_between(self, start: datetime, end: datetime, now: datetime) -> list[tuple[datetime, datetime]]:
        """(starts_at, ends_at) of every live Booking that overlaps [start, end)."""
        query = self._select().where(is_live(now), Booking.starts_at < end, Booking.ends_at > start)
        return [(row.starts_at, row.ends_at) for row in self.session.scalars(query)]


def businesses_with_due_requests(session: Session, now: datetime) -> list[uuid.UUID]:
    """Every Business that has at least one overdue request, each once (Story 6.9, AR-6).

    The ONE cross-tenant read of the sweep: it has no Business yet, so it skips the tenant
    filter on purpose. That is allowed only inside the audited system_scope("expiry_sweep").
    It reads ids only; each Business's own job then does the write in its tenant scope.
    """
    require_system_scope()
    query = select(Booking.business_id).where(is_expired(now)).distinct()
    return list(session.scalars(query))


class QuoteRepository(TenantRepository[PriceQuote]):
    """Database access for price_quotes (Story 6.5). Tenant-filtered like every repository."""

    model = PriceQuote

    def newest_open(
        self, conversation_id: uuid.UUID, service_id: uuid.UUID, now: datetime, since: datetime | None = None
    ) -> PriceQuote | None:
        """The newest unexpired quote for this chat AND this Service, accepted or not, that has
        not made a Booking yet.

        The Service is part of the question: a quote for Fan repair says nothing about AC repair.
        A quote that made a Booking is used up (Story 6.6 review): one quote, one Booking
        (UNIQUE quote_id). When that request expires or is declined, the chat gets a NEW quote.
        uuid7 ids grow with time, so "newest" is the biggest id.
        since: the chat's booking round start (issue #125). A quote made before it belongs to an
        old job, even when accepted and unused: left out, so the new job shows its own Price.
        """
        used = select(Booking.id).where(Booking.quote_id == PriceQuote.id).exists()
        query = self._select().where(
            PriceQuote.conversation_id == conversation_id,
            PriceQuote.service_id == service_id,
            PriceQuote.expires_at > now,
            ~used,
        )
        if since is not None:
            query = query.where(PriceQuote.created_at > since)
        return self.session.scalars(query.order_by(PriceQuote.id.desc()).limit(1)).first()

    def usable(self, quote_id: uuid.UUID, conversation_id: uuid.UUID, now: datetime) -> PriceQuote | None:
        """This quote, if a Booking Request may use it now (Story 6.6): it belongs to THIS chat,
        it was accepted by a chip tap, and it has not expired. None otherwise."""
        query = self._select().where(
            PriceQuote.id == quote_id,
            PriceQuote.conversation_id == conversation_id,
            PriceQuote.accepted_at.is_not(None),
            PriceQuote.expires_at > now,
        )
        return self.session.scalars(query).first()

    def accept(self, quote_id: uuid.UUID, conversation_id: uuid.UUID, now: datetime) -> bool:
        """Accept a quote. True when it is accepted after this call (now, or by an earlier tap).

        One guarded UPDATE: the checks and the write are one step, so two taps at once cannot
        both "win" and a quote that expires in between is never accepted (AR-14).
          UPDATE price_quotes SET accepted_at = now
          WHERE id = :q AND conversation_id = :c AND accepted_at IS NULL AND expires_at > now
        0 rows changed: the quote is expired, unknown, another chat's, or ALREADY accepted. Only
        the last one is still a yes (a double tap), so we look once more to tell them apart.
        """
        changed = self.update_where(
            {"accepted_at": now},
            PriceQuote.id == quote_id,
            PriceQuote.conversation_id == conversation_id,
            PriceQuote.accepted_at.is_(None),
            PriceQuote.expires_at > now,
        )
        if changed == 1:
            return True
        query = self._select().where(
            PriceQuote.id == quote_id,
            PriceQuote.conversation_id == conversation_id,
            PriceQuote.accepted_at.is_not(None),
            PriceQuote.expires_at > now,
        )
        return self.session.scalars(query.limit(1)).first() is not None
