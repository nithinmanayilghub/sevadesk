# Database access for inbox. Only inbox's own files use it (AD-2).
#
# Every locked read also sets populate_existing=True. Why: SQLAlchemy keeps one in-memory copy
# per row it has already read in this session (the "identity map"). A second SELECT of the same
# row normally hands back that OLD copy. After waiting for a lock, we must see the NEW values
# (for example a last_seq another request just raised), so we ask SQLAlchemy to refresh the copy.
import uuid
from datetime import datetime
from typing import NamedTuple

from sqlalchemy import Select, and_, func, literal, select, tuple_
from sqlalchemy.dialects.postgresql import insert

from app.core.repository import TenantRepository
from app.core.tenancy import current_business_id
from app.modules.inbox.models import PINNED, Conversation, Customer, Message, VisitorToken
from app.modules.inbox.schemas import InboxCursor


class CustomerCounts(NamedTuple):
    """A Customer's data size, by name, so a caller cannot mix up the two numbers."""

    conversations: int
    messages: int


def _locked[T](query: Select[T]) -> Select[T]:
    # FOR UPDATE: other transactions wait for this row until ours ends. Refresh the copy too.
    return query.with_for_update().execution_options(populate_existing=True)


def _with_newest_message() -> Select[tuple[Conversation, Message]]:
    """This Business's Conversations, each with its newest Message (the Inbox list, the Dashboard).

    It reads two tenant tables in one JOIN, so it writes the tenant filter by hand: the base
    class filters one model only. The join itself also matches business_id. The newest Message
    is the one with seq = last_seq; (business_id, conversation_id, seq) is unique, so the join
    finds exactly one, through that unique index."""
    return (
        select(Conversation, Message)
        .join(
            Message,
            and_(
                Message.business_id == Conversation.business_id,
                Message.conversation_id == Conversation.id,
                Message.seq == Conversation.last_seq,
            ),
        )
        .where(Conversation.business_id == current_business_id())
    )


class CustomerRepository(TenantRepository[Customer]):
    model = Customer

    def lock(self, customer_id: uuid.UUID) -> Customer | None:
        """This Business's Customer, LOCKED (story 4.5), or None (missing or another Business's).

        The delete (4.5) and the Agent's phone link (6.4) lock a Customer row, so they go in line.

        FOR NO KEY UPDATE, not FOR UPDATE: "I will change this row, but never its id". Two
        lockers still wait for each other. But a foreign-key check from another transaction
        (a KEY SHARE lock: "does this Customer still exist?") is NOT blocked. A Customer send
        needs that check: it updates its chat row twice, and Postgres checks the foreign key
        again on the second update. With FOR UPDATE, that send would wait for us while we wait
        for its visitor token: a deadlock (found by test_phone_link_races_send_and_delete).
        A DELETE of the row still takes the full lock, at the moment it runs."""
        query = self._select().where(Customer.id == customer_id).with_for_update(key_share=True)
        return self.session.scalars(query.execution_options(populate_existing=True)).one_or_none()

    def by_ids(self, ids: set[uuid.UUID]) -> list[Customer]:
        """This Business's Customers with these ids (the Calendar, story 5.4). Others are left out."""
        return list(self.session.scalars(self._select().where(Customer.id.in_(ids))))

    def find_by_phone(self, phone: str) -> Customer | None:
        """This Business's Customer with this phone (already normalized: "+91" + 10 digits)."""
        return self.session.scalars(self._select().where(Customer.phone == phone)).one_or_none()


class VisitorTokenRepository(TenantRepository[VisitorToken]):
    model = VisitorToken

    def find(self, token_hash: str) -> VisitorToken | None:
        return self.session.scalars(self._select().where(VisitorToken.token_hash == token_hash)).one_or_none()

    def ensure(self, token_hash: str) -> None:
        """Insert this browser's row if it is not there yet.

        INSERT … ON CONFLICT DO NOTHING: if two first sends arrive at once, the second insert
        waits for the first, then does nothing (no IntegrityError, no 500). The tenant filter is
        written by hand here, because the base class only builds SELECTs and add() (like
        WorkingHoursRepository.replace_week).
        """
        statement = (
            insert(VisitorToken)
            .values(id=uuid.uuid7(), business_id=current_business_id(), token_hash=token_hash)
            .on_conflict_do_nothing(index_elements=["business_id", "token_hash"])
        )
        self.session.execute(statement)

    def ensure_and_lock(self, token_hash: str) -> VisitorToken:
        """This browser's row, made if needed and LOCKED: its sends now wait in line, one at a time.

        A Customer delete (story 4.5) can hold this row's lock and then delete the row. A send
        that waited for that lock then finds NO row (under READ COMMITTED, a locked read skips a
        row deleted meanwhile). So we make the row once more: this browser starts fresh, as a
        new Customer. The second row is our own and not committed yet, so no one can delete it.
        """
        query = _locked(self._select().where(VisitorToken.token_hash == token_hash))
        self.ensure(token_hash)
        row = self.session.scalars(query).one_or_none()
        if row is None:
            # A delete removed the row while we waited for its lock: make it again.
            self.ensure(token_hash)
            row = self.session.scalars(query).one()
        return row

    def lock_ids(self, ids: list[uuid.UUID]) -> None:
        """Lock these rows (story 4.5). In id order, so two callers always lock in the same order."""
        self.session.scalars(_locked(self._select().where(VisitorToken.id.in_(ids)).order_by(VisitorToken.id))).all()


class ConversationRepository(TenantRepository[Conversation]):
    model = Conversation

    def newest_for_visitor(self, visitor_token_id: uuid.UUID, *, lock: bool) -> Conversation | None:
        """The visitor's newest Conversation, in ONE query (locked if lock=True)."""
        query = (
            self._select()
            .where(Conversation.visitor_token_id == visitor_token_id)
            .order_by(Conversation.created_at.desc(), Conversation.id.desc())
            .limit(1)
        )
        return self.session.scalars(_locked(query) if lock else query).one_or_none()

    def lock(self, conversation_id: uuid.UUID) -> Conversation | None:
        """This Business's Conversation with this id, LOCKED (story 4.4), or None.

        Another Business's id gives None, like a missing one: the tenant filter hides it.
        """
        return self.session.scalars(_locked(self._select().where(Conversation.id == conversation_id))).one_or_none()

    def visitor_token_ids_of(self, customer_id: uuid.UUID) -> list[uuid.UUID]:
        """The visitor tokens this Customer's Conversations point at (no lock: these ids never change)."""
        # Starts from _select(), so the tenant filter comes from the one place that adds it (AD-3).
        query = (
            self._select()
            .where(Conversation.customer_id == customer_id)
            .with_only_columns(Conversation.visitor_token_id, maintain_column_froms=True)
            .distinct()
        )
        return list(self.session.scalars(query))

    def lock_for_customer(self, customer_id: uuid.UUID) -> list[uuid.UUID]:
        """Lock this Customer's Conversations, in id order. Returns their ids."""
        query = _locked(self._select().where(Conversation.customer_id == customer_id).order_by(Conversation.id))
        return [conversation.id for conversation in self.session.scalars(query)]

    def move_to_customer(self, from_customer_id: uuid.UUID, to_customer_id: uuid.UUID) -> int:
        """Give every Conversation of one Customer to another, in one UPDATE (story 6.4).
        The caller locks the rows first. Returns how many moved. update_where adds the tenant filter."""
        return self.update_where({"customer_id": to_customer_id}, Conversation.customer_id == from_customer_id)

    def count_for_customer(self, customer_id: uuid.UUID) -> CustomerCounts:
        """How many Conversations and Messages this Customer has, for the Customer detail sheet."""
        # Starts from _select() (the tenant filter, AD-3). The join also matches business_id.
        # count(DISTINCT id): each Conversation is counted once, however many Messages it has.
        query = (
            self._select()
            .where(Conversation.customer_id == customer_id)
            .outerjoin(
                Message,
                and_(Message.business_id == Conversation.business_id, Message.conversation_id == Conversation.id),
            )
            .with_only_columns(
                func.count(func.distinct(Conversation.id)), func.count(Message.id), maintain_column_froms=True
            )
        )
        conversations, messages = self.session.execute(query).one()
        return CustomerCounts(conversations=conversations, messages=messages)

    def inbox_page(self, after: InboxCursor | None, limit: int) -> list[tuple[Conversation, Message]]:
        """Up to limit + 1 Conversations with their newest Message, in the Inbox order (story 4.3).

        The JOIN and its tenant filter: _with_newest_message.
        The extra row is not shown: it only tells the caller "there is a next page".
        """
        query = (
            _with_newest_message()
            .order_by(PINNED.desc(), Conversation.last_message_at.desc(), Conversation.id.desc())
            .limit(limit + 1)
        )
        if after is not None:
            # Row compare: "comes after the cursor row in this order". Every part sorts DESC,
            # so "after" means "less than" for the whole row (false < true for PINNED).
            sort_key = tuple_(PINNED.self_group(), Conversation.last_message_at, Conversation.id)
            query = query.where(sort_key < tuple_(literal(after.pinned), after.last_message_at, after.conversation_id))
        return [(conversation, message) for conversation, message in self.session.execute(query)]

    def in_handoff(self) -> list[tuple[Conversation, Message]]:
        """Every Conversation in Handoff with its newest Message, newest activity first (Story 8.1:
        the Dashboard's "Needs human" rows). The same JOIN as inbox_page."""
        query = _with_newest_message().where(PINNED)
        query = query.order_by(Conversation.last_message_at.desc(), Conversation.id.desc())
        return [(conversation, message) for conversation, message in self.session.execute(query)]

    def by_ids(self, ids: set[uuid.UUID]) -> list[Conversation]:
        """This Business's Conversations with these ids (Story 8.1). Others are left out."""
        return list(self.session.scalars(self._select().where(Conversation.id.in_(ids))))

    def count_created_between(self, start: datetime | None, end: datetime | None) -> int:
        """How many Conversations were STARTED in [start, end) (Story 8.1: chats this week).
        None = no limit on that side (story 10.1: all time)."""
        query = self._select()
        if start is not None:
            query = query.where(Conversation.created_at >= start)
        if end is not None:
            query = query.where(Conversation.created_at < end)
        return self.session.scalar(query.with_only_columns(func.count(), maintain_column_froms=True))

    def count_needs_human(self) -> int:
        """How many of this Business's Conversations are in Handoff. Uses the Inbox index."""
        # Starts from _select(), so the tenant filter comes from the one place that adds it
        # (AD-3); with_only_columns swaps the selected rows for count(*), FROM and WHERE stay.
        query = self._select().where(PINNED).with_only_columns(func.count(), maintain_column_froms=True)
        return self.session.scalar(query)


class NewestSeqs(NamedTuple):
    """The newest seq written by each side of a chat (0 = none yet). Story 6.1."""

    customer: int  # the newest Customer Message
    # The newest Message from the Business side: the Agent, a team member, the system. A notice
    # (Story 9.3) is not a reply: a Customer who waits for an answer still waits after it.
    reply: int


class MessageRepository(TenantRepository[Message]):
    model = Message

    def newest_seqs(self, conversation_id: uuid.UUID) -> NewestSeqs:
        """Both newest seqs in ONE query. Starts from _select(), so the tenant filter stays (AD-3).

        FILTER (WHERE ...) is Postgres for "count only these rows in this max()".
        """
        is_customer = Message.author_type == "customer"
        query = (
            self._select()
            .where(Message.conversation_id == conversation_id)
            .with_only_columns(
                func.coalesce(func.max(Message.seq).filter(is_customer), 0),
                func.coalesce(func.max(Message.seq).filter(~is_customer, ~Message.is_notice), 0),
            )
        )
        customer, reply = self.session.execute(query).one()
        return NewestSeqs(customer=customer, reply=reply)

    def count_agent_since(self, conversation_id: uuid.UUID, since: datetime) -> int:
        """How many Agent Messages this chat got from `since` on (story 6.10). Starts from
        _select(), so the tenant filter stays (AD-3). System fallbacks are not Agent replies."""
        query = (
            self._select()
            .where(
                Message.conversation_id == conversation_id,
                Message.author_type == "agent",
                Message.created_at >= since,
            )
            .with_only_columns(func.count())
        )
        return self.session.execute(query).scalar_one()

    def last_messages(self, conversation_id: uuid.UUID, limit: int) -> list[Message]:
        """The newest `limit` Messages, returned oldest first (the Agent's view of a long chat)."""
        query = (
            self._select().where(Message.conversation_id == conversation_id).order_by(Message.seq.desc()).limit(limit)
        )
        return list(reversed(self.session.scalars(query).all()))

    def list_after(self, conversation_id: uuid.UUID, after_seq: int) -> list[Message]:
        """The Messages with seq > after_seq, oldest first (after_seq=0: all of them)."""
        query = (
            self._select()
            .where(Message.conversation_id == conversation_id, Message.seq > after_seq)
            .order_by(Message.seq)
        )
        return list(self.session.scalars(query))

    def by_seq(self, conversation_id: uuid.UUID, seq: int) -> Message | None:
        """The Message at this place in the chat, or None. Tenant-filtered (AD-3)."""
        query = self._select().where(Message.conversation_id == conversation_id, Message.seq == seq)
        return self.session.scalars(query).one_or_none()

    def find_by_client_id(self, conversation_id: uuid.UUID, client_message_id: uuid.UUID) -> Message | None:
        query = self._select().where(
            Message.conversation_id == conversation_id, Message.client_message_id == client_message_id
        )
        return self.session.scalars(query).one_or_none()
