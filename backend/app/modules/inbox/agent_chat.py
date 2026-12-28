# The Agent's front door into inbox (2026-12-16 refactor; AD-2, AD-8). The agent module imports
# THIS file and inbox.schemas, never inbox.service (an import-linter contract checks it). Every
# rule for "may the Agent touch this chat now?" lives here, behind a few functions:
# - agent_history / save_agent_reply / save_fallback_reply: read the chat a job must answer, and
#   save its reply or the FR-22 fallback, each only while that reply is still owed (AR-12, FR-21).
# - agent_replies_since: the chat turn limit (story 6.10).
# - booking_details / save_booking_details: the details the Agent collects (stories 6.4, 6.5).
# - lock_chat_for_agent / lock_chat_for_request / ChatTaken: THE write gate (FR-21). Lock order
#   (AD-15): any capacity lock first, the Conversation row last.
# No commit here: the entry point owns the transaction (AD-15). No value is ever logged (AD-13).
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime

from opentelemetry import trace
from pydantic_core import PydanticCustomError
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.core.versions import mark_conversation_changed
from app.modules.bookings import service as bookings_service
from app.modules.bookings.schemas import CustomerMove, RequestFor
from app.modules.business import service as business_service
from app.modules.inbox.conversation import append, message_out, owed_chat, start_handoff
from app.modules.inbox.customer_chats import LockedChats, lock_customer
from app.modules.inbox.models import Conversation, Message
from app.modules.inbox.repository import ConversationRepository, CustomerRepository, MessageRepository
from app.modules.inbox.schemas import (
    DETAIL_FIELDS,
    BookingDetailsIn,
    BookingDetailsStatus,
    ChatAction,
    MessageOut,
    clean_detail,
    clean_name,
    detect_lang,
    normalize_phone,
)

logger = logging.getLogger(__name__)


# How many Messages the Agent reads: enough for one booking chat, and a cap on AI cost.
HISTORY_LIMIT = 30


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
    capacity lock (AD-15). The address and the problem are copied onto the request (Story 9.1); the
    visitor token and the IP hash are only for the anti-hoarding counts (AR-14)."""
    conversation = _lock_agent_chat(session, conversation_id)
    return RequestFor(
        customer_id=conversation.customer_id,
        conversation_id=conversation.id,
        address=conversation.address,
        problem=conversation.problem,
        visitor_token_id=conversation.visitor_token_id,
        client_ip_hash=conversation.client_ip_hash,
    )


def agent_history(session: Session, conversation_id: uuid.UUID, upto_seq: int) -> list[MessageOut] | None:
    """The chat the Agent should answer (the newest HISTORY_LIMIT Messages, oldest first), or
    None if the job for upto_seq must not answer. No lock: this is only an early check, so a
    dropped job skips the AI call. save_agent_reply checks again, under the lock."""
    if owed_chat(session, conversation_id, upto_seq, lock=False) is None:
        return None
    return [message_out(row) for row in MessageRepository(session).last_messages(conversation_id, HISTORY_LIMIT)]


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
    conversation = owed_chat(session, conversation_id, upto_seq, lock=True)
    if conversation is None:
        return None
    saved_actions = [action.model_dump(mode="json") for action in actions or []]
    message = Message(author_type="agent", body=body, lang=detect_lang(body), actions=saved_actions)
    return append(session, conversation, message)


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
    conversation = owed_chat(session, conversation_id, upto_seq, lock=True)
    if conversation is None:
        return None
    body = HANDOFF_STARTED_TEXT if reason in HANDOFF_COPY_REASONS else AGENT_FALLBACK_TEXT
    saved = append(session, conversation, Message(author_type="system", body=body, lang="en"))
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
# The Agent's save tool calls save_booking_details; its prompt shows booking_details().missing.
# No value is ever logged or traced (AD-13).

PHONE_ERROR = "Not a valid Indian mobile number. Ask the Customer again."
PHONE_ALREADY_SET = "A phone is already saved for this chat. The team can change it."
SERVICE_ERROR = "Not one of this Business's Services. Use a service_id from the Services list."
DETAIL_ERROR = "Too long or has characters we cannot save. Ask again."


@dataclass(frozen=True)
class ChatDetails:
    """Where this chat's booking details stand, read in ONE place.
    service_id: the Service saved for this chat, or None. It may be a Service turned off since;
      then "service_id" is in missing again, so the chat goes back to the collect step and no
      Price is shown.
    missing: the details still needed, in DETAIL_FIELDS order. Names only, never values.
    round_started_at: when the chat's current booking round started (issue #125), or None for
      the first round. Bookings and quotes made before it no longer count."""

    service_id: uuid.UUID | None
    missing: list[str]
    round_started_at: datetime | None = None


def booking_details(session: Session, conversation_id: uuid.UUID) -> ChatDetails:
    """The chat's chosen Service and its missing details (Stories 6.4, 6.5).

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
    return ChatDetails(
        service_id=conversation.service_id,
        missing=[field for field in DETAIL_FIELDS if not have[field]],
        round_started_at=conversation.booking_round_started_at,
    )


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
    return BookingDetailsStatus(saved=saved, errors=errors, missing=booking_details(session, conversation_id).missing)


def start_new_booking(session: Session, conversation_id: uuid.UUID) -> BookingDetailsStatus:
    """Start a new booking round in this chat (issue #125): the Customer asks for another job
    after the last Booking was closed. Only the Agent's tool calls this, and only when the flow
    offers it (agent/flow.py: the newest Booking is closed, never an open request).

    Forgets the JOB (problem, Service) and keeps the PERSON (name, phone, address): it is the
    same Customer. Sets booking_round_started_at with the DATABASE clock (now()), the clock that
    bookings.created_at and price_quotes.created_at use, so "made before the round" is exact.
    Only while the Agent has the chat (FR-21): otherwise ChatTaken, and nothing is written.
    Calling it twice is harmless: the job stays cleared, the round just starts a moment later."""
    conversation = _lock_agent_chat(session, conversation_id)
    conversation.problem = None
    conversation.service_id = None
    conversation.booking_round_started_at = func.now()
    session.flush()  # write now, so a database error shows inside this tool call
    # The Chat Page shows the chat's Booking: the old one is gone from it now, so polls read again.
    mark_conversation_changed(session, conversation_id)
    return BookingDetailsStatus(saved=[], errors={}, missing=booking_details(session, conversation_id).missing)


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
