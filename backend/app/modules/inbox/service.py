# The inbox front door (AD-2). Other modules call only these functions.
# - message_out: one Message row as MessageOut. The poll (poll.py) and the sends both use it.
# - receive_message: save one Customer Message, once, with the next seq (AR-12, AR-13).
# - start_handoff / end_handoff: the ONLY code that changes a Conversation's state (AD-10,
#   AR-15; a unit test guards this). reply / take_over / give_back call them (story 4.4).
# - customer_details / delete_customer: the Customer detail sheet and the DPDP delete (story 4.5).
# - create_phone_booking / create_conversation_booking: a team member books a job (story 5.2).
# - calendar: the Calendar's jobs from bookings, plus each Customer's name and phone (story 5.4).
# - reply_pending / ReplyJob / agent_history / save_agent_reply: the Agent's side (story 6.1).
#   The agent module calls only these; the rules for "may the Agent answer now?" live HERE.
# - save_fallback_reply: the FR-22 message plus a Handoff when the Agent cannot answer (story 6.2).
# - missing_booking_details / save_booking_details: the details the Agent collects (story 6.4).
#
# This file is channel-neutral (NFR-9): it gets a Channel (channel.py) and never sees a
# cookie or a phone number. No commit here: the request owns the transaction (AD-15).
#
# Lock order: the Channel takes its own locks first (webchat: the visitor-token row), then
# returns the Conversation row locked. Any new flow takes them in the same order.
import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from opentelemetry import trace
from pydantic_core import PydanticCustomError
from sqlalchemy.orm import Session

from app.core.client_ip import ip_hash
from app.core.errors import AppError, NotFound
from app.core.rate_limit import AttemptLimiter
from app.core.redis_client import get_redis
from app.core.tenancy import current_business_id
from app.core.versions import mark_conversation_changed
from app.modules.accounts import service as accounts_service
from app.modules.accounts.schemas import Actor, Permission
from app.modules.bookings import service as bookings_service
from app.modules.bookings.schemas import (
    BookingBadge,
    BookingFor,
    BookingOut,
    CalendarOut,
    CalendarView,
    CustomerFacts,
    CustomerMove,
    RequestFor,
)
from app.modules.bookings.service import slot_text
from app.modules.business import service as business_service
from app.modules.inbox.channel import Channel
from app.modules.inbox.customer_chats import LockedChats, lock_customer
from app.modules.inbox.models import Conversation, Customer, Message
from app.modules.inbox.repository import (
    ConversationRepository,
    CustomerRepository,
    MessageRepository,
    NewestSeqs,
)
from app.modules.inbox.schemas import (
    DETAIL_FIELDS,
    BookingDetailsIn,
    BookingDetailsStatus,
    BookingRequestCard,
    ChatAction,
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
    clean_detail,
    clean_name,
    detect_lang,
    normalize_phone,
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


def message_out(row: Message) -> MessageOut:
    return MessageOut(
        seq=row.seq,
        author_type=row.author_type,
        body=row.body,
        lang=row.lang,
        client_message_id=row.client_message_id,
        actions=row.actions,
        created_at=row.created_at,
    )


def chat_unavailable() -> AppError:
    """The 503 for a Redis failure on a chat route (fail closed, like the limiters)."""
    return AppError("dependency_unavailable", CHAT_UNAVAILABLE, 503)


# ---------------------------------------------------------------- the Agent's side (story 6.1, AD-7)


def reply_pending(state: str, seqs: NewestSeqs) -> bool:
    """THE rule for "the Agent still owes a reply": the Agent has the chat, and the newest
    Customer Message is newer than the newest Business-side Message. Derived, never stored
    (AR-12): the poll and the reply job both ask this one function."""
    return state == "agent" and seqs.customer > seqs.reply


@dataclass(frozen=True)
class ReplyJob:
    """An Agent reply is owed: send it AFTER the commit. Made here; reply_dispatch.py turns it
    into queue jobs. The service never touches the queue (no enqueue inside a transaction, AR-4)."""

    business_id: uuid.UUID
    conversation_id: uuid.UUID
    seq: int  # the newest Customer Message: the job answers every Customer Message up to it


def _reply_job(conversation: Conversation, seqs: NewestSeqs) -> ReplyJob | None:
    if not reply_pending(conversation.state, seqs):
        return None
    return ReplyJob(business_id=current_business_id(), conversation_id=conversation.id, seq=seqs.customer)


# How many Messages the Agent reads: enough for one booking chat, and a cap on AI cost.
HISTORY_LIMIT = 30


def _may_answer(conversation: Conversation | None, seqs: NewestSeqs, upto_seq: int) -> bool:
    """Can the job for upto_seq answer now? Yes only if a reply is owed (agent state, Customer
    waiting) AND upto_seq is still the newest Customer Message. A newer one means a newer job
    will answer all of them (AR-12), so this job steps aside."""
    return conversation is not None and reply_pending(conversation.state, seqs) and seqs.customer == upto_seq


class ChatTaken(Exception):
    """The Agent no longer has this chat: a person took it, or it was deleted (FR-21). Raised by
    lock_chat_for_agent. The Agent's code action runner ends the turn with no reply: none is owed."""


def lock_chat_for_agent(session: Session, conversation_id: uuid.UUID) -> None:
    """THE check before any Agent write (FR-21): lock the chat's row, then make sure the Agent
    still has the chat. Raises ChatTaken when it does not, so the caller's whole transaction
    rolls back and writes nothing. Returns nothing: the row stays inside inbox (AD-2).

    The row lock makes check-and-write one step: a Take over waits for the same lock, so it cannot
    slip in between. Lock order (AD-15): call it AFTER any capacity lock the write needs (the
    capacity lock comes first, the Conversation row last). agent.actions.run_write calls it for
    the Agent's writes that take no capacity lock."""
    _lock_agent_chat(session, conversation_id)


def _lock_agent_chat(session: Session, conversation_id: uuid.UUID) -> Conversation:
    """lock_chat_for_agent for inbox's own code, which goes on to write the locked row."""
    conversation = ConversationRepository(session).lock(conversation_id)
    if conversation is None or conversation.state != "agent":
        raise ChatTaken()
    return conversation


def lock_chat_for_request(session: Session, conversation_id: uuid.UUID) -> RequestFor:
    """The callback of bookings.create_request (Story 6.6): lock the chat, check the Agent still
    has it (lock_chat_for_agent, raises ChatTaken), and say who asks. bookings calls it AFTER the
    capacity lock (AD-15). The address goes onto the request; the visitor token and the IP hash
    are only for the anti-hoarding counts (AR-14)."""
    conversation = _lock_agent_chat(session, conversation_id)
    return RequestFor(
        customer_id=conversation.customer_id,
        conversation_id=conversation.id,
        address=conversation.address,
        visitor_token_id=conversation.visitor_token_id,
        client_ip_hash=conversation.client_ip_hash,
    )


def agent_history(session: Session, conversation_id: uuid.UUID, upto_seq: int) -> list[MessageOut] | None:
    """The chat the Agent should answer (the newest HISTORY_LIMIT Messages, oldest first), or
    None if the job for upto_seq must not answer. No lock: this is only an early check, so a
    dropped job skips the AI call. save_agent_reply checks again, under the lock."""
    conversation = ConversationRepository(session).get(conversation_id)
    messages = MessageRepository(session)
    if not _may_answer(conversation, messages.newest_seqs(conversation_id), upto_seq):
        return None
    return [message_out(row) for row in messages.last_messages(conversation_id, HISTORY_LIMIT)]


def save_agent_reply(
    session: Session,
    conversation_id: uuid.UUID,
    upto_seq: int,
    body: str,
    actions: list[ChatAction] | None = None,
) -> MessageOut | None:
    """Save the Agent's reply, or None if it must be dropped (FR-21, AR-12).

    The row lock makes check-and-save one step: a Customer send or a take-over waits for the
    same lock, so neither can slip in between the check and the save.
    actions: the buttons ("chips") to show under the reply, e.g. one per Service (story 6.4).
    """
    conversation = ConversationRepository(session).lock(conversation_id)
    if not _may_answer(conversation, MessageRepository(session).newest_seqs(conversation_id), upto_seq):
        return None
    saved_actions = [action.model_dump(mode="json") for action in actions or []]
    message = Message(author_type="agent", body=body, lang=detect_lang(body), actions=saved_actions)
    return _append(session, conversation, message)


def agent_replies_since(session: Session, conversation_id: uuid.UUID, since: datetime) -> int:
    """How many Agent replies this chat got from `since` on: the chat turn limit (story 6.10).
    Derived from the Messages, so no new table or counter."""
    return MessageRepository(session).count_agent_since(conversation_id, since)


# The FR-22 message: what the Customer sees when the Agent cannot answer.
AGENT_FALLBACK_TEXT = "We got your message. The team will reply soon."
# UX Voice table, "Handoff started" (stories 6.3, 6.10): the Customer sees this when a cost limit or
# a guard stopped the Agent (HANDOFF_COPY_REASONS). It never says "cap" or "budget": the Customer
# only needs to know a person will reply.
HANDOFF_STARTED_TEXT = "Connecting you to the team. Someone will reply here."
# Reasons that mean "a person will reply" (stories 6.10, 6.11): a cost limit or a guard stopped the
# Agent, or the Agent handed off on purpose (hand_off),
# not an error. The Customer sees the Handoff copy. Every other
# reason is a failure, and the Customer sees the FR-22 copy.
HANDOFF_COPY_REASONS = frozenset({"daily_cap", "monthly_budget", "chat_limit", "guardrail", "hand_off"})


def save_fallback_reply(session: Session, conversation_id: uuid.UUID, upto_seq: int, reason: str) -> MessageOut | None:
    """The Agent could not answer (story 6.2, FR-22): save the FR-22 message and hand the chat
    to a person. Returns None, and changes nothing, if no reply is owed by the job for upto_seq.

    It uses the SAME check as save_agent_reply, under the same row lock. So a fallback never
    lands after a real reply, during a Handoff, or twice (the job and the guard may both try):
    after the first one, the state is handoff and a Business-side Message is the newest.

    reason says why the Agent could not answer: ai_failed, deadline, lock_busy, guard,
    enqueue_lost, cap_unavailable (Redis could not count), tool_failed (a database error in a
    tool, story 6.4), or one of HANDOFF_COPY_REASONS (the Handoff copy): daily_cap, monthly_budget,
    chat_limit (story 6.10), guardrail (story 6.7), hand_off (the AI asked for a person, story 6.11).
    Every caller gets the
    same log line and trace event from here.
    """
    conversation = ConversationRepository(session).lock(conversation_id)
    if not _may_answer(conversation, MessageRepository(session).newest_seqs(conversation_id), upto_seq):
        return None
    body = HANDOFF_STARTED_TEXT if reason in HANDOFF_COPY_REASONS else AGENT_FALLBACK_TEXT
    saved = _append(session, conversation, Message(author_type="system", body=body, lang="en"))
    start_handoff(session, conversation)
    # WARNING: the Customer got no AI answer. Except hand_off: the Agent handed off on purpose, which
    # is not a failure, so INFO (Story 6.7). The seq and the reason only, never the text (AD-13).
    # Written before the caller commits: if the commit fails, the caller's own error is logged too.
    level = logging.INFO if reason == "hand_off" else logging.WARNING
    logger.log(level, "agent fallback saved", extra={"seq": upto_seq, "reason": reason})
    trace.get_current_span().add_event("agent.fallback", {"reason": reason})
    return saved


# ---------------------------------------------------------------- booking details (story 6.4, FR-16)
# The Agent collects five details before a booking. The phone lives on the Customer (it links
# chats to one Customer, AR-10); the name, address, problem, and Service live on the Conversation.
# The Agent's save tool calls save_booking_details; its prompt shows missing_booking_details.
# No value is ever logged or traced (AD-13).

PHONE_ERROR = "Not a valid Indian mobile number. Ask the Customer again."
PHONE_ALREADY_SET = "A phone is already saved for this chat. The team can change it."
SERVICE_ERROR = "Not one of this Business's Services. Use a service_id from the Services list."
DETAIL_ERROR = "Too long or has characters we cannot save. Ask again."


def missing_booking_details(session: Session, conversation_id: uuid.UUID) -> list[str]:
    """The details this chat still needs, in DETAIL_FIELDS order. Names only, never values.

    The name counts only when given in THIS chat (conversation.name), never the Customer's
    stored name: a phone that matches a known Customer must not tell the visitor anything (AR-10).
    A Service that was turned off after it was chosen is missing again."""
    conversation = ConversationRepository(session).get_or_raise(conversation_id)
    customer = CustomerRepository(session).get_or_raise(conversation.customer_id)
    have = {
        "name": conversation.name is not None,
        "phone": customer.phone is not None,
        "address": conversation.address is not None,
        "problem": conversation.problem is not None,
        "service_id": conversation.service_id is not None and _is_active_service(session, conversation.service_id),
    }
    return [field for field in DETAIL_FIELDS if not have[field]]


def chosen_service_id(session: Session, conversation_id: uuid.UUID) -> uuid.UUID | None:
    """The Service saved for this chat, or None (Story 6.5). The Agent asks bookings for its quote.

    It may be a Service that was turned off since: missing_booking_details then lists
    service_id again, so the chat goes back to the collect step and no Price is shown."""
    return ConversationRepository(session).get_or_raise(conversation_id).service_id


def _is_active_service(session: Session, service_id: uuid.UUID) -> bool:
    try:
        business_service.get_active_service(session, service_id)
    except NotFound:
        return False
    return True


def save_booking_details(
    session: Session, conversation_id: uuid.UUID, details: BookingDetailsIn
) -> BookingDetailsStatus:
    """Save what the Customer told the Agent. Each field is checked alone: good ones are saved,
    bad ones go to errors with what the Agent should do. None or blank = not given.

    Only while the Agent has the chat (FR-21): otherwise it raises ChatTaken, and the caller's
    transaction rolls back, so nothing is saved.
    Saving the same values twice changes nothing (a retried tool call is harmless).

    Lock order (AD-15): the phone FIRST (it may take the capacity lock, then Customer, visitor
    token, and Conversation rows, like a Customer delete), and only THEN this Conversation's row.
    Taking the Conversation row first would invert that order and could deadlock."""
    conversations = ConversationRepository(session)
    # A first check without a lock: stop early when a person has the chat. Checked again under
    # the row lock below, before the other fields are written.
    conversation = conversations.get(conversation_id)
    if conversation is None or conversation.state != "agent":
        raise ChatTaken()
    given = {field: value.strip() for field, value in details.model_dump().items() if value and value.strip()}
    saved: list[str] = []
    errors: dict[str, str] = {}

    # A person may take the chat while the phone saves. Then the chat lock below raises
    # ChatTaken, and the caller's transaction rolls back: the phone (or the move) is undone too.
    if "phone" in given:
        error = _save_phone(session, conversation, given["phone"])
        if error is None:
            saved.append("phone")
        else:
            errors["phone"] = error

    conversation = _lock_agent_chat(session, conversation_id)  # after the phone's capacity lock
    customer = CustomerRepository(session).get_or_raise(conversation.customer_id)

    if "name" in given:
        try:
            conversation.name = clean_name(given["name"])
            # The Customer takes the name too, while this chat owns it alone (no phone yet), or
            # when it has none. A known Customer's stored name is never changed by a visitor.
            if customer.phone is None or customer.name is None:
                customer.name = conversation.name
            saved.append("name")
        except PydanticCustomError:
            errors["name"] = DETAIL_ERROR
    for field in ("address", "problem"):
        if field in given:
            try:
                setattr(conversation, field, clean_detail(given[field]))
                saved.append(field)
            except ValueError:
                errors[field] = DETAIL_ERROR
    if "service_id" in given:
        try:
            conversation.service_id = business_service.get_active_service(
                session, uuid.UUID(given["service_id"])
            ).service_id
            saved.append("service_id")
        except ValueError, NotFound:
            errors["service_id"] = SERVICE_ERROR

    session.flush()  # write now, so a database error shows inside this tool call
    # In DETAIL_FIELDS order, whatever order the fields were handled in.
    saved = [field for field in DETAIL_FIELDS if field in saved]
    return BookingDetailsStatus(saved=saved, errors=errors, missing=missing_booking_details(session, conversation_id))


def _save_phone(session: Session, conversation: Conversation, raw: str) -> str | None:
    """Save the chat's phone. Returns None when saved, or the error for the Agent.

    A chat sets its phone ONCE: only while its Customer has no phone. A Customer that already has
    a phone is never changed or merged by a chat (R1).
    A NEW phone goes on the chat's Customer. A KNOWN phone (a Customer the team booked by phone)
    moves this chat, its Bookings, and its visitor's chats to that Customer, and deletes the
    empty chat Customer (option A). The Agent gets "saved" in both cases, so a visitor cannot
    learn whether a phone is known (AR-10).

    Lock order (AD-15): bookings.link_customer_phone takes the capacity lock first, then runs
    link() below, which locks the chat's rows through customer_chats (the chat's Customer, the
    known Customer, visitor tokens, Conversations) before any write."""
    try:
        phone = normalize_phone(raw)
    except PydanticCustomError:
        return PHONE_ERROR
    # What link() did, for after it. It cannot return these: it returns the Booking move.
    error: list[str] = []
    moved: list[LockedChats] = []

    def link() -> CustomerMove | None:
        # Read the chat's Customer again, now that we hold the capacity lock: an overlapping job
        # for this chat may have moved it to a known Customer while we waited.
        session.refresh(conversation, ["customer_id"])
        chat_customer = lock_customer(session, conversation.customer_id)
        if chat_customer is None:
            raise ChatTaken()  # the Customer, and so this chat, was deleted during this turn
        if chat_customer.customer.phone is not None:
            if chat_customer.customer.phone != phone:
                error.append(PHONE_ALREADY_SET)
            return None  # the same phone again: nothing to do (idempotent)
        known = CustomerRepository(session).find_by_phone(phone)
        chats = chat_customer.lock_chats(known.id if known else None)
        if chats.other is None:
            chats.set_phone(phone)
            return None
        moved.append(chats)
        return chats.move_to_other()

    bookings_service.link_customer_phone(session, link)
    if error:
        return error[0]
    if moved:
        # The Conversations and Bookings point at the known Customer now: delete the empty one.
        moved[0].delete_moved_customer()
    return None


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
        return message_out(existing), _reply_job(conversation, messages.newest_seqs(conversation.id))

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
    saved = _append(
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
    return saved, _reply_job(conversation, messages.newest_seqs(conversation.id))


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


def _append(session: Session, conversation: Conversation, message: Message) -> MessageOut:
    """Save one Message at the end of a Conversation. The caller holds the row lock.

    Shared by the Customer send and the team reply, so both number, sort, and announce a
    Message the same way.
    """
    # The next number. Safe because we hold the row lock: nobody else can take it meanwhile.
    conversation.last_seq += 1
    message.conversation_id = conversation.id
    message.seq = conversation.last_seq
    row = MessageRepository(session).add(message)
    # add() flushed the INSERT; refresh reads back created_at and actions the database filled in.
    session.refresh(row)
    # The Inbox order (story 4.3). max(): now() is when the transaction STARTED, so a send that
    # started earlier but waited for the lock can save later with an older time. Never go back.
    conversation.last_message_at = max(conversation.last_message_at, row.created_at)
    # Open Chat Pages and Inbox screens must see it: raise the version, after the commit (AD-7).
    mark_conversation_changed(session, conversation.id)
    return message_out(row)


# ---------------------------------------------------------------- Conversation state (AD-10)
# Two rules for both setters:
# - The caller holds the Conversation row lock, so two members clicking at once go in line.
# - No real change -> no version bump: open screens are told "changed" only when it did.


def _state_changed(session: Session, conversation: Conversation, old_state: str) -> None:
    """After a real state change: tell open screens, and note it in this request's trace."""
    mark_conversation_changed(session, conversation.id)
    # A timed note in the trace: only the two states, no person and no text.
    trace.get_current_span().add_event("conversation.state_changed", {"from": old_state, "to": conversation.state})


def start_handoff(session: Session, conversation: Conversation) -> None:
    """A person takes the chat: the Agent stops replying (FR-21). From any state, also closed
    (the Customer wrote again). Already handoff: nothing changes."""
    if conversation.state != "handoff":
        old_state = conversation.state
        conversation.state = "handoff"
        _state_changed(session, conversation, old_state)


def end_handoff(session: Session, conversation: Conversation) -> None:
    """Give the chat back to the Agent (FR-21). Only from handoff: agent or closed stay as they are."""
    if conversation.state == "handoff":
        conversation.state = "agent"
        _state_changed(session, conversation, "handoff")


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
    return _append(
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
    job = _reply_job(conversation, MessageRepository(session).newest_seqs(conversation.id))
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
# the 3 Inbox poll routes. An Inbox tab with a chat open polls 3 routes every 5 s = 36 a minute,
# so 120 a minute is room for 3 tabs (a phone and a laptop, say). A 60 s window keeps a lockout short.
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
        return BookingFor(customer_id=conversation.customer_id, conversation_id=conversation.id)

    return bookings_service.book_for_customer(session, actor, data, chat_customer)


# ---------------------------------------------------------------- The Calendar (story 5.4, FR-26)


def calendar(session: Session, actor: Actor, view: CalendarView, day: date | None) -> CalendarOut:
    """The jobs of one Calendar view, with each Customer's name and phone.

    bookings owns the Calendar (the Role check, the own-jobs filter, the window); inbox owns
    Customers. So inbox hands bookings a lookup, and bookings calls it AFTER its filter, with
    only the Customer ids of the jobs this Actor may see. No name or phone in any trace (AD-13).
    """

    def describe_customers(ids: set[uuid.UUID]) -> dict[uuid.UUID, CustomerFacts]:
        return {
            row.id: CustomerFacts(name=row.name, phone=row.phone) for row in CustomerRepository(session).by_ids(ids)
        }

    return bookings_service.list_calendar(session, actor, view, day, describe_customers)


# ---------------------------------------------------------------- Booking Requests (story 6.8, FR-25)
# Staff confirm, change or decline a request; the Customer learns it as ONE system Message, which
# the Chat Page poll already shows (AD-7). Lock order (AD-15): bookings goes FIRST (Role check,
# capacity lock, guarded UPDATE); only then do we lock the chat row and write our Message. The
# capacity lock is held until the commit, so the order is the same as every other flow.
# The copy is UX Voice and Tone, word for word. agent/context.py reads these two markers to
# show the AI a neutral line instead (the AI never sees a Slot time).
CONFIRMED_PREFIX = "Confirmed: "
DECLINED_MARKER = " can't take this request. Reason: "


def booking_request_card(session: Session, actor: Actor, conversation_id: uuid.UUID) -> BookingRequestCard | None:
    """The Booking Request card of one chat, or None (no open request).

    Role check first; then the chat must be ours (another Business's id is a 404, never a 403).
    No name, phone or problem in any trace or log (AD-13)."""
    accounts_service.require_roles(actor, Permission.USE_INBOX_AND_BOOKINGS)
    conversation = ConversationRepository(session).get_or_raise(conversation_id)
    request = bookings_service.open_request_for_chat(session, actor, conversation.id)
    if request is None:
        return None
    customer = CustomerRepository(session).get(request.customer_id)
    return BookingRequestCard(
        **request.model_dump(),
        customer_name=conversation.name or (customer.name if customer else None),
        customer_phone=customer.phone if customer else None,
        problem=conversation.problem,
    )


def confirm_request(session: Session, actor: Actor, booking_id: uuid.UUID, data: RequestConfirmIn | None) -> BookingOut:
    """Confirm a Booking Request (FR-25), then tell the Customer "Confirmed: …"."""
    technician_id = data.technician_membership_id if data is not None else None
    booking = bookings_service.confirm_request(session, actor, booking_id, technician_id)  # bookings first
    _tell_customer(session, booking, _confirmed_text(session, booking))
    return booking


def change_request(session: Session, actor: Actor, booking_id: uuid.UUID, data: RequestChangeIn) -> BookingOut:
    """Move a Booking Request to a new Slot and confirm it (FR-25); the line names the NEW time."""
    booking = bookings_service.change_request(session, actor, booking_id, data)  # bookings first
    _tell_customer(session, booking, _confirmed_text(session, booking))
    return booking


def decline_request(session: Session, actor: Actor, booking_id: uuid.UUID, data: RequestDeclineIn) -> BookingOut:
    """Decline a Booking Request with a reason (FR-25); its Slot is free, the Customer is told why."""
    booking = bookings_service.decline_request(session, actor, booking_id)  # bookings first
    _tell_customer(session, booking, decline_text(business_service.business_name(session), data.reason))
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


def _tell_customer(session: Session, booking: BookingOut, body: str) -> None:
    """Save the decision line in the request's chat: a system Message, under the chat row lock.

    The chat state does not change (a decision is not a Handoff). A request always has a chat;
    a missing one means it was deleted meanwhile, which rolls the whole decision back (404)."""
    conversation = ConversationRepository(session).lock(booking.conversation_id) if booking.conversation_id else None
    if conversation is None:
        raise NotFound()
    _append(session, conversation, Message(author_type="system", body=body, lang="en"))
