# The inbox front door (AD-2). Other modules call only these functions.
# - message_out: one Message row as MessageOut. The poll (poll.py) and the sends both use it.
# - receive_message: save one Customer Message, once, with the next seq (AR-12, AR-13).
# - reply / take_over / give_back: a team member answers or moves the Handoff (story 4.4).
# - customer_details / delete_customer: the Customer detail sheet and the DPDP delete (story 4.5).
# - create_phone_booking / create_conversation_booking: a team member books a job (story 5.2).
# - calendar: the Calendar's jobs from bookings, plus each Customer's name and phone (story 5.4).
# - own_jobs: the Jobs page, the asker's own jobs, with the same Customer lookup (Story 9.1).
# - save_job_step, complete_booking: a job moves on; bookings owns all the rules, and the Customer
#   gets one line in the chat (Stories 9.2, 9.3).
# The Conversation lifecycle (append, Handoff state, "reply owed") is in conversation.py; the
# Agent's own side (its chat reads, saves, and write gate) is in agent_chat.py.
#
# This file is channel-neutral (NFR-9): it gets a Channel (channel.py) and never sees a
# cookie or a phone number. No commit here: the request owns the transaction (AD-15).
#
# Lock order: the Channel takes its own locks first (webchat: the visitor-token row), then
# returns the Conversation row locked. Any new flow takes them in the same order.
import logging
import uuid
from datetime import date, datetime
from typing import Any

from opentelemetry import trace
from sqlalchemy.orm import Session

from app.core.client_ip import ip_hash
from app.core.errors import AppError, NotFound
from app.core.rate_limit import AttemptLimiter
from app.core.redis_client import get_redis
from app.core.tenancy import current_business_id
from app.modules.accounts import service as accounts_service
from app.modules.accounts.schemas import Actor, Permission
from app.modules.bookings import service as bookings_service
from app.modules.bookings.schemas import (
    BookingBadge,
    BookingFor,
    BookingOut,
    BookingRequestOut,
    CalendarOut,
    CalendarView,
    CustomerFacts,
    JobsOut,
    JobStep,
    JobStepOut,
)
from app.modules.bookings.service import slot_text
from app.modules.business import service as business_service
from app.modules.inbox.channel import Channel
from app.modules.inbox.conversation import (
    ReplyJob,
    append,
    end_handoff,
    message_out,
    reply_job,
    start_handoff,
)
from app.modules.inbox.customer_chats import lock_customer
from app.modules.inbox.models import Conversation, Customer, Message
from app.modules.inbox.repository import (
    ConversationRepository,
    CustomerRepository,
    MessageRepository,
    VisitorTokenRepository,
)
from app.modules.inbox.schemas import (
    CONFIRMED_PREFIX,
    DECLINED_MARKER,
    PROGRESS_PREFIXES,
    BookingRequestCard,
    ChatSendIn,
    ChipRef,
    ConversationBookingIn,
    ConversationStateOut,
    CustomerOut,
    InboxCursor,
    InboxPage,
    InboxRow,
    MessageOut,
    NeedsHumanCount,
    PhoneBookingIn,
    RequestChangeIn,
    RequestConfirmIn,
    RequestDeclineIn,
    SendMessageIn,
    detect_lang,
    preview,
)

logger = logging.getLogger(__name__)

# Send limits (NFR-5), counted in Redis. Per IP is high on purpose: Indian mobile carriers put
# many phones behind one IP address (CGNAT). Both count per Business (AD-3 key rule).
CHAT_SEND_IP_LIMIT = 120
CHAT_SEND_CONVERSATION_LIMIT = 30
CHAT_SEND_WINDOW_SECONDS = 600  # 10 minutes; also how long the lock lasts
CHAT_UNAVAILABLE = "Chat is not available right now. Please try again."


class TooManyMessages(AppError):
    def __init__(self, retry_after: int):
        super().__init__(
            code="too_many_messages",
            message="You are sending messages too fast. Please wait a few minutes.",
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )


def chat_send_ip_limiter() -> AttemptLimiter:
    """Per IP, per Business. The router counts it BEFORE any database work. Key: "<business_id>:<ip>"."""
    return AttemptLimiter(get_redis(), "chat_send:ip", CHAT_SEND_IP_LIMIT, CHAT_SEND_WINDOW_SECONDS, CHAT_UNAVAILABLE)


def chat_send_conversation_limiter() -> AttemptLimiter:
    """Per Conversation. Key: "<business_id>:<conversation_id>"."""
    return AttemptLimiter(
        get_redis(), "chat_send:conv", CHAT_SEND_CONVERSATION_LIMIT, CHAT_SEND_WINDOW_SECONDS, CHAT_UNAVAILABLE
    )


def chat_unavailable() -> AppError:
    """The 503 for a Redis failure on a chat route (fail closed, like the limiters)."""
    return AppError("dependency_unavailable", CHAT_UNAVAILABLE, 503)


def receive_message(
    session: Session, channel: Channel, data: ChatSendIn, client_ip: str
) -> tuple[MessageOut, ReplyJob | None]:
    """Save one Customer Message, or return it if this client_message_id was already saved.

    Also returns the agent_reply job to enqueue after the commit, or None when no reply is owed
    (a person has the chat). A retry gets a job too: the job sees "already answered" and stops.
    client_ip: the sender's IP (core.client_ip). Only its hash is saved, on the chat (Story 6.6).
    """
    # 1. The sender's Conversation, LOCKED: other writers to it wait until we commit.
    conversation = channel.open_conversation(session)
    # The newest send's IP, as a one-way hash, for the per-IP limit on Booking Requests (AR-14).
    # Also on a retry: it is the same browser, and its newest IP is the one that counts.
    conversation.client_ip_hash = ip_hash(client_ip)
    messages = MessageRepository(session)

    # 2. A retry of a Message we already saved (the answer got lost): hand back the same one.
    #    Checked BEFORE the limit, so a retry is never refused as "too many".
    existing = messages.find_by_client_id(conversation.id, data.client_message_id)
    if existing is not None:
        return message_out(existing), reply_job(session, conversation)

    # 3. Count it (count first, like log-in: many sends at once cannot all slip past 0).
    wait = chat_send_conversation_limiter().hit(f"{current_business_id()}:{conversation.id}")
    if wait is not None:
        raise TooManyMessages(retry_after=wait)  # the rollback undoes anything step 1 made

    # 4. A chip tap: copy the real chip from our own saved Agent reply (Story 6.5, AR-13).
    actions = _tapped_chip(messages, conversation.id, data.chip)
    # A copied chip also gives the text: its own label. So a crafted body ("Accept ₹1") can never
    # sit next to a real chip, and the team reads exactly what the Customer tapped.
    body = actions[0]["label"] if actions else data.body

    # 5. Save it with the next number, and tell open screens.
    saved = append(
        session,
        conversation,
        Message(
            author_type="customer",
            body=body,
            lang=detect_lang(body),
            client_message_id=data.client_message_id,
            actions=actions,
        ),
    )
    # 6. Ask the Agent for a reply, if the Agent has this chat (AR-12).
    return saved, reply_job(session, conversation)


def _tapped_chip(messages: MessageRepository, conversation_id: uuid.UUID, chip: ChipRef | None) -> list[dict[str, Any]]:
    """The chip the Customer tapped, copied from OUR saved Agent reply. [] when it is not valid.

    The browser sends only seq + index, never the chip itself. So a forged quote_id or Price
    cannot get in: we copy only what the server saved (AR-13). The tap counts only when:
    - the Message at seq is an Agent reply,
    - it is the newest Business-side Message (a newer Agent, team, or system Message makes
      its chips stale: the chat has moved on), and
    - index points at one of its chips.
    Anything else (a stale or forged tap) is not an error: the Message is saved as plain text.
    The caller holds the Conversation row lock, so no reply can be saved in between.
    """
    if chip is None:
        return []
    row = messages.by_seq(conversation_id, chip.seq)
    if row is None or row.author_type != "agent":
        return []
    if chip.seq != messages.newest_seqs(conversation_id).reply or chip.index >= len(row.actions):
        return []
    return [row.actions[chip.index]]


def _locked_for_member(session: Session, actor: Actor, conversation_id: uuid.UUID) -> Conversation:
    """The Conversation a team member acts on, LOCKED. The Role check comes first, so a
    Technician never learns whether an id exists. Another Business's id is a 404, never a 403."""
    accounts_service.require_roles(actor, Permission.USE_INBOX_AND_BOOKINGS)
    conversation = ConversationRepository(session).lock(conversation_id)
    if conversation is None:
        raise NotFound()
    return conversation


def reply(session: Session, actor: Actor, conversation_id: uuid.UUID, data: SendMessageIn) -> MessageOut:
    """Save a team member's reply (FR-24). Replying starts a Handoff: the Agent pauses."""
    conversation = _locked_for_member(session, actor, conversation_id)
    # A retry of a reply we already saved (the answer got lost): hand back the same one.
    existing = MessageRepository(session).find_by_client_id(conversation.id, data.client_message_id)
    if existing is not None:
        return message_out(existing)
    start_handoff(session, conversation)
    return append(
        session,
        conversation,
        Message(
            author_type="user",
            author_membership_id=actor.membership_id,
            body=data.body,
            lang=detect_lang(data.body),
            client_message_id=data.client_message_id,
        ),
    )


def take_over(session: Session, actor: Actor, conversation_id: uuid.UUID) -> ConversationStateOut:
    """The Handoff bar's "Take over" (UX-DR12)."""
    conversation = _locked_for_member(session, actor, conversation_id)
    start_handoff(session, conversation)
    return ConversationStateOut(state=conversation.state)


def give_back(
    session: Session, actor: Actor, conversation_id: uuid.UUID
) -> tuple[ConversationStateOut, ReplyJob | None]:
    """The Handoff bar's "Give back to Agent" (UX-DR12).

    Also returns an agent_reply job if the Customer wrote during the Handoff and nobody
    answered: no job was enqueued then, so without this one the Chat Page would wait forever.
    """
    conversation = _locked_for_member(session, actor, conversation_id)
    end_handoff(session, conversation)
    job = reply_job(session, conversation)
    return ConversationStateOut(state=conversation.state), job


INBOX_PAGE_SIZE = 20


class InvalidCursor(AppError):
    def __init__(self):
        super().__init__(code="invalid_cursor", message="This list is out of date. Reload the page.", status_code=422)


def _row(conversation: Conversation, newest: Message, booking_badge: BookingBadge | None) -> InboxRow:
    return InboxRow(
        booking_badge=booking_badge,
        conversation_id=conversation.id,
        state=conversation.state,
        last_message_preview=preview(newest.body),
        last_message_at=conversation.last_message_at,
    )


def list_inbox(session: Session, actor: Actor, cursor: str | None, limit: int) -> InboxPage:
    """One page of the Inbox: Needs Human first, then newest activity first (FR-23).

    cursor=None is the first page. A page's next_cursor names its last row; the next page
    starts right after that row (keyset paging), so a chat never shows twice or goes missing.
    """
    accounts_service.require_roles(actor, Permission.USE_INBOX_AND_BOOKINGS)
    after = None
    if cursor is not None:
        after = InboxCursor.parse(cursor)
        if after is None:
            raise InvalidCursor()
    rows = ConversationRepository(session).inbox_page(after, limit)
    shown = rows[:limit]
    next_cursor = None
    if len(rows) > limit:  # the extra row came back: there is a next page
        last, _ = shown[-1]
        next_cursor = InboxCursor(
            pinned=last.state == "handoff", last_message_at=last.last_message_at, conversation_id=last.id
        ).format()
    facts = business_service.inbox_facts(session)
    # The Booking pill (Stories 6.8, 6.9): one call for the whole page, derived on read.
    badges = bookings_service.chat_request_badges(session, {conversation.id for conversation, _ in shown})
    return InboxPage(
        conversations=[_row(conversation, newest, badges.get(conversation.id)) for conversation, newest in shown],
        next_cursor=next_cursor,
        chat_slug=facts.chat_slug,
        timezone=facts.timezone,
    )


# The Inbox poll limit (AD-7: poll endpoints are rate-limited). One budget per team member, for
# the 3 Inbox poll routes and the Dashboard (story 8.1). An Inbox tab with a chat open polls 3
# routes every 5 s = 36 a minute; a Dashboard tab polls 1 = 12 a minute. So 120 a minute is room
# for 3 tabs (a phone and a laptop, say). A 60 s window keeps a lockout short.
INBOX_POLL_LIMIT = 120
INBOX_POLL_WINDOW_SECONDS = 60


class TooManyInboxPolls(AppError):
    def __init__(self, retry_after: int):
        super().__init__(
            code="too_many_requests",
            message="The inbox is busy. Please try again in a minute.",
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )


def inbox_poll_limiter() -> AttemptLimiter:
    """Per member, per Business. Key: "<business_id>:<membership_id>". Redis down = 503."""
    return AttemptLimiter(
        get_redis(), "inbox_poll", INBOX_POLL_LIMIT, INBOX_POLL_WINDOW_SECONDS, "The inbox is not available right now."
    )


def count_inbox_poll(actor: Actor) -> None:
    """Count one Inbox request. Raises TooManyInboxPolls (429), or 503 if Redis is down."""
    wait = inbox_poll_limiter().hit(f"{actor.business_id}:{actor.membership_id}")
    if wait is not None:
        raise TooManyInboxPolls(retry_after=wait)


def count_needs_human(session: Session, actor: Actor) -> NeedsHumanCount:
    """How many Conversations are in Handoff (Needs Human), for the Inbox tab's red number."""
    accounts_service.require_roles(actor, Permission.USE_INBOX_AND_BOOKINGS)
    return NeedsHumanCount(count=ConversationRepository(session).count_needs_human())


# ---------------------------------------------------------------- Delete a Customer (NFR-8, AD-13)


def customer_details(session: Session, actor: Actor, conversation_id: uuid.UUID) -> CustomerOut:
    """The Customer of this Conversation, for the Customer detail sheet. Owner only.

    The Role check comes first, so Staff and Technicians never learn whether an id exists.
    """
    accounts_service.require_roles(actor, Permission.MANAGE_CUSTOMER_DATA)
    conversation = ConversationRepository(session).get_or_raise(conversation_id)  # 404 if not ours
    customer = CustomerRepository(session).get_or_raise(conversation.customer_id)
    counts = ConversationRepository(session).count_for_customer(customer.id)
    return CustomerOut(
        customer_id=customer.id,
        created_at=customer.created_at,
        conversation_count=counts.conversations,
        message_count=counts.messages,
        booking_count=bookings_service.count_for_customer(session, customer.id),  # bookings owns that table
    )


def delete_customer(session: Session, actor: Actor, customer_id: uuid.UUID) -> None:
    """Delete a Customer and ALL their data, in this request's one transaction (AD-13, AD-15).

    Either every row goes, or (on any error, the rollback) none does: never a half delete.

    Lock order (AD-15): bookings.delete_for_customer owns it. It checks the Role, takes the
    capacity lock (the FIRST lock of this flow, like every Booking flow), deletes the Bookings,
    and only THEN calls delete_own_rows below. Inside it, customer_chats locks the Customer, their
    visitor tokens, then their Conversations: the same order as a Customer send. A send that is
    saving right now holds those locks; we wait for it, and then delete its new Message too.
    Flows that take locks in the same order can only queue, never deadlock.
    """
    counts = {"conversations": 0, "messages": 0}

    def delete_own_rows() -> None:
        # The Customer row first: a second delete of the same Customer waits here, then gets a 404.
        customer = lock_customer(session, customer_id)
        if customer is None:
            raise NotFound()  # missing, already deleted, or another Business's (the filter hides it)
        chats = customer.lock_chats()
        counts["messages"] = chats.delete_all()
        counts["conversations"] = len(chats.conversation_ids)

    deleted_bookings = bookings_service.delete_for_customer(session, actor, customer_id, delete_own_rows)
    # A timed note in this request's trace: counts only, no ids and no text (NFR-8).
    trace.get_current_span().add_event("customer.deleted", {**counts, "bookings": deleted_bookings})


# ---------------------------------------------------------------- Bookings by the team (story 5.2)
# Lock order (AD-15, AR-23): bookings.book_for_customer owns it. It checks the Role, takes the
# capacity lock, and only THEN calls our callback, which reads or writes inbox's own rows.


def create_phone_booking(session: Session, actor: Actor, data: PhoneBookingIn) -> BookingOut:
    """A confirmed Booking for a Customer who phoned (FR-27): no Conversation.

    The Customer is found by phone, or made with this name and phone. A found Customer keeps
    its stored name. No name or phone in any trace or log (AD-13).
    """

    def find_or_make_customer() -> BookingFor:
        # Runs under the capacity lock: two phone-ins with one new phone go in line, and the
        # second one finds the Customer the first one made.
        customers = CustomerRepository(session)
        customer = customers.find_by_phone(data.customer_phone)
        if customer is None:
            customer = customers.add(Customer(name=data.customer_name, phone=data.customer_phone))
        return BookingFor(customer_id=customer.id)

    return bookings_service.book_for_customer(session, actor, data, find_or_make_customer)


def create_conversation_booking(
    session: Session, actor: Actor, conversation_id: uuid.UUID, data: ConversationBookingIn
) -> BookingOut:
    """A confirmed Booking made by hand from a Conversation (UJ-2, FR-27).

    It is for that Conversation's Customer. Any Conversation state is fine (agent, handoff,
    closed), and the state does not change. Another Business's id is a 404.
    """

    def chat_customer() -> BookingFor:
        conversation = ConversationRepository(session).get_or_raise(conversation_id)
        return BookingFor(
            customer_id=conversation.customer_id,
            conversation_id=conversation.id,
            # The job keeps its own copy: the chat's details can change later (Story 9.1).
            address=conversation.address,
            problem=conversation.problem,
        )

    return bookings_service.book_for_customer(session, actor, data, chat_customer)


# ---------------------------------------------------------------- The Calendar and the Jobs page (FR-26, FR-32)


def _customer_facts(session: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, CustomerFacts]:
    """The name and phone of these Customers, in ONE query. The Calendar and the Jobs page use it."""
    return {row.id: CustomerFacts(name=row.name, phone=row.phone) for row in CustomerRepository(session).by_ids(ids)}


def calendar(session: Session, actor: Actor, view: CalendarView, day: date | None) -> CalendarOut:
    """The jobs of one Calendar view, with each Customer's name and phone.

    bookings owns the Calendar (the Role check, the own-jobs filter, the window); inbox owns
    Customers. So inbox hands bookings a lookup, and bookings calls it AFTER its filter, with
    only the Customer ids of the jobs this Actor may see. No name or phone in any trace (AD-13).
    """
    return bookings_service.list_calendar(session, actor, view, day, lambda ids: _customer_facts(session, ids))


def own_jobs(session: Session, actor: Actor) -> JobsOut:
    """The jobs assigned to the person who asks (Story 9.1, FR-32), with each Customer's name and
    phone. Same seam as the Calendar: bookings checks and filters, then calls our lookup.
    No name, phone, address or problem in any trace or log (AD-13)."""
    return bookings_service.list_own_jobs(session, actor, lambda ids: _customer_facts(session, ids))


def save_job_step(session: Session, actor: Actor, booking_id: uuid.UUID, step: JobStep) -> JobStepOut:
    """One tap: "On the way", "Started" or "Done" on the asker's own job (Story 9.2, FR-33), then
    the Customer learns it (Story 9.3, FR-34). A repeated tap wrote nothing, so it tells nothing."""
    saved = bookings_service.save_own_step(session, actor, booking_id, step)  # bookings first
    if saved.written:
        _tell_progress(session, saved.conversation_id, saved.service_id, step)
    return saved.answer


def complete_booking(session: Session, actor: Actor, booking_id: uuid.UUID) -> BookingOut:
    """Owner or Staff mark a job as done, on the Calendar or the Dashboard (FR-27). The Customer
    gets the same "Done" line as from the Technician's tap. A second complete is a 409 in bookings."""
    booking = bookings_service.complete_booking(session, actor, booking_id)  # bookings first
    _tell_progress(session, booking.conversation_id, booking.service_id, "done")
    return booking


def _tell_progress(session: Session, conversation_id: uuid.UUID | None, service_id: uuid.UUID, step: JobStep) -> None:
    """ "On the way: {Service}." in the job's chat (FR-34). A phone-in job has no chat: nothing to do.

    A notice: the Customer may still wait for an answer to a question, so this line must not
    count as one (Message.is_notice)."""
    if conversation_id is None:
        return
    service_name = business_service.service_names(session, {service_id})[service_id]
    _tell_customer(session, conversation_id, f"{PROGRESS_PREFIXES[step]}{service_name}.", is_notice=True)


# ---------------------------------------------------------------- Booking Requests (story 6.8, FR-25)
# Staff confirm, change or decline a request; the Customer learns it as ONE system Message, which
# the Chat Page poll already shows (AD-7). Lock order (AD-15): bookings goes FIRST (Role check,
# capacity lock, guarded UPDATE); only then do we lock the chat row and write our Message. The
# capacity lock is held until the commit, so the order is the same as every other flow.
# The copy is UX Voice and Tone, word for word. agent/context.py reads these two markers to
# show the AI a neutral line instead (the AI never sees a Slot time).


def booking_request_card(session: Session, actor: Actor, conversation_id: uuid.UUID) -> BookingRequestCard | None:
    """The Booking Request card of one chat, or None (no open request).

    Role check first; then the chat must be ours (another Business's id is a 404, never a 403).
    No name, phone or problem in any trace or log (AD-13)."""
    accounts_service.require_roles(actor, Permission.USE_INBOX_AND_BOOKINGS)
    conversation = ConversationRepository(session).get_or_raise(conversation_id)
    request = bookings_service.open_request_for_chat(session, actor, conversation.id)
    if request is None:
        return None
    return _card(request, conversation, CustomerRepository(session).get(request.customer_id))


def _card(request: BookingRequestOut, chat: Conversation | None, customer: Customer | None) -> BookingRequestCard:
    """bookings' request facts plus the Customer facts inbox owns. The name saved in this chat
    wins over the Customer's stored name (AR-10: a known phone never reveals a stored name)."""
    return BookingRequestCard(
        **request.model_dump(),
        customer_name=(chat.name if chat else None) or (customer.name if customer else None),
        customer_phone=customer.phone if customer else None,
        problem=chat.problem if chat else None,
    )


# ---------------------------------------------------------------- The Dashboard (Story 8.1, FR-28)
# The Dashboard owns no tables (AR-1), so these reads live here, where the chats and Customers
# are. Each checks the Role first, reads only, and names no Customer in any trace (AD-13).


def waiting_request_cards(session: Session, actor: Actor) -> list[BookingRequestCard]:
    """Every waiting Booking Request as the SAME card the chat shows, soonest expiry first.

    bookings checks the Role and finds the requests. Then ONE query for their chats and ONE
    for their Customers, however many requests there are (no query per card)."""
    requests = bookings_service.waiting_requests(session, actor)
    if not requests:
        return []
    chat_ids = {request.conversation_id for request in requests if request.conversation_id is not None}
    chats = {chat.id: chat for chat in ConversationRepository(session).by_ids(chat_ids)}
    customer_ids = {request.customer_id for request in requests}
    customers = {customer.id: customer for customer in CustomerRepository(session).by_ids(customer_ids)}
    return [
        _card(request, chats.get(request.conversation_id), customers.get(request.customer_id)) for request in requests
    ]


def handoff_rows(session: Session, actor: Actor) -> list[InboxRow]:
    """Every Conversation in Handoff (Needs Human), newest activity first, as Inbox rows."""
    accounts_service.require_roles(actor, Permission.SEE_DASHBOARD)
    rows = ConversationRepository(session).in_handoff()
    badges = bookings_service.chat_request_badges(session, {conversation.id for conversation, _ in rows})
    return [_row(conversation, newest, badges.get(conversation.id)) for conversation, newest in rows]


def count_new_conversations(session: Session, actor: Actor, start: datetime | None, end: datetime | None) -> int:
    """How many Conversations started in [start, end). None = no limit on that side. The caller
    works out the window on the Business clock."""
    accounts_service.require_roles(actor, Permission.SEE_DASHBOARD)
    return ConversationRepository(session).count_created_between(start, end)


def confirm_request(session: Session, actor: Actor, booking_id: uuid.UUID, data: RequestConfirmIn | None) -> BookingOut:
    """Confirm a Booking Request (FR-25), then tell the Customer "Confirmed: …"."""
    technician_id = data.technician_membership_id if data is not None else None
    booking = bookings_service.confirm_request(session, actor, booking_id, technician_id)  # bookings first
    _tell_customer(session, booking.conversation_id, _confirmed_text(session, booking))
    return booking


def change_request(session: Session, actor: Actor, booking_id: uuid.UUID, data: RequestChangeIn) -> BookingOut:
    """Move a Booking Request to a new Slot and confirm it (FR-25); the line names the NEW time."""
    booking = bookings_service.change_request(session, actor, booking_id, data)  # bookings first
    _tell_customer(session, booking.conversation_id, _confirmed_text(session, booking))
    return booking


def decline_request(session: Session, actor: Actor, booking_id: uuid.UUID, data: RequestDeclineIn) -> BookingOut:
    """Decline a Booking Request with a reason (FR-25); its Slot is free, the Customer is told why."""
    booking = bookings_service.decline_request(session, actor, booking_id)  # bookings first
    _tell_customer(session, booking.conversation_id, decline_text(business_service.business_name(session), data.reason))
    return booking


def decline_text(business: str, reason: str) -> str:
    """ "{Business} can't take this request. Reason: {reason}." with exactly one end mark:
    the team's own "!" or "?" stays; extra periods go (never "Reason: X.." or "X?.")."""
    reason = reason.rstrip(".")
    end = "" if reason.endswith(("!", "?")) else "."
    return f"{business}{DECLINED_MARKER}{reason}{end}"


def _confirmed_text(session: Session, booking: BookingOut) -> str:
    """ "Confirmed: {Service}, {date}, {time}." on the Business clock (UX Voice and Tone)."""
    service_name = business_service.service_names(session, {booking.service_id})[booking.service_id]
    when = slot_text(booking.starts_at, business_service.business_clock(session).tz)
    return f"{CONFIRMED_PREFIX}{service_name}, {when}."


def _tell_customer(session: Session, conversation_id: uuid.UUID | None, body: str, *, is_notice: bool = False) -> None:
    """Save one system line in the Booking's chat, under the chat row lock.

    The chat state does not change (a decision or a job step is not a Handoff). A request always has
    a chat, and _tell_progress skips a phone-in job. So a missing chat means it was deleted
    meanwhile, which rolls everything back (404)."""
    conversation = ConversationRepository(session).lock(conversation_id) if conversation_id else None
    if conversation is None:
        raise NotFound()
    append(session, conversation, Message(author_type="system", body=body, lang="en", is_notice=is_notice))


# ---------------------------------------------------------------- the demo reset (story 8.2)


def delete_business_rows(session: Session) -> None:
    """Delete ALL of the current Business's inbox rows (the demo reset). No commit here.

    Call it AFTER bookings.delete_business_rows (bookings point at Customers and chats).
    Order inside: Messages point at chats; chats point at visitor tokens and Customers."""
    MessageRepository(session).delete_where()
    ConversationRepository(session).delete_where()
    VisitorTokenRepository(session).delete_where()
    CustomerRepository(session).delete_where()
