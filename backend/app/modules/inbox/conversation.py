# The Conversation lifecycle (2026-12-18 refactor; AD-7, AD-10, AR-12, AR-15). The ONE place for
# what happens to a chat once a writer holds its row lock:
# - append: a Message goes on the end of the chat (next seq, Inbox order, version bump).
# - start_handoff / end_handoff: the ONLY code that changes a Conversation's state (a unit test
#   guards this).
# - reply_pending / reply_job / ReplyJob: "the Agent owes a reply", derived, never stored.
# - owed_chat: the Conversation an Agent job may still answer, or None (the job steps aside).
# - message_out: one Message row as MessageOut.
#
# Both sides of the chat call this module: the team's side (service.py: Customer sends, Staff
# replies, system lines) and the Agent's side (agent_chat.py). Neither imports the other.
# No commit here: the entry point owns the transaction (AD-15).
import uuid
from dataclasses import dataclass

from opentelemetry import trace
from sqlalchemy.orm import Session

from app.core.tenancy import current_business_id
from app.core.versions import mark_conversation_changed
from app.modules.inbox.models import Conversation, Message
from app.modules.inbox.repository import ConversationRepository, MessageRepository, NewestSeqs
from app.modules.inbox.schemas import MessageOut


def message_out(row: Message) -> MessageOut:
    return MessageOut(
        seq=row.seq,
        author_type=row.author_type,
        body=row.body,
        lang=row.lang,
        client_message_id=row.client_message_id,
        actions=row.actions,
        created_at=row.created_at,
        is_notice=row.is_notice,
    )


# ---------------------------------------------------------------- "the Agent owes a reply" (story 6.1)


def reply_pending(state: str, seqs: NewestSeqs) -> bool:
    """THE rule for "the Agent still owes a reply": the Agent has the chat, and the newest
    Customer Message is newer than the newest Business-side Message (a notice, like "On the way",
    does not count: newest_seqs leaves it out). Derived, never stored
    (AR-12): the poll and the reply job both ask this one function."""
    return state == "agent" and seqs.customer > seqs.reply


@dataclass(frozen=True)
class ReplyJob:
    """An Agent reply is owed: send it AFTER the commit. Made here; reply_dispatch.py turns it
    into queue jobs. This module never touches the queue (no enqueue inside a transaction, AR-4)."""

    business_id: uuid.UUID
    conversation_id: uuid.UUID
    seq: int  # the newest Customer Message: the job answers every Customer Message up to it


def reply_job(session: Session, conversation: Conversation) -> ReplyJob | None:
    """The agent_reply job to enqueue after the commit, or None when no reply is owed."""
    seqs = MessageRepository(session).newest_seqs(conversation.id)
    if not reply_pending(conversation.state, seqs):
        return None
    return ReplyJob(business_id=current_business_id(), conversation_id=conversation.id, seq=seqs.customer)


def owed_chat(session: Session, conversation_id: uuid.UUID, upto_seq: int, *, lock: bool) -> Conversation | None:
    """The Conversation the Agent job for upto_seq may still answer, or None.

    Yes only if a reply is owed (agent state, Customer waiting) AND upto_seq is still the newest
    Customer Message. A newer one means a newer job will answer all of them (AR-12), so this job
    steps aside. lock=True takes the row lock first, so check-and-write is one step: a Customer
    send or a Take over waits for the same lock and cannot slip in between. lock=False is only
    an early check (it skips an AI call); the write must check again with lock=True."""
    repository = ConversationRepository(session)
    conversation = repository.lock(conversation_id) if lock else repository.get(conversation_id)
    if conversation is None:
        return None
    seqs = MessageRepository(session).newest_seqs(conversation_id)
    if not (reply_pending(conversation.state, seqs) and seqs.customer == upto_seq):
        return None
    return conversation


# ---------------------------------------------------------------- the append


def append(session: Session, conversation: Conversation, message: Message) -> MessageOut:
    """Save one Message at the end of a Conversation. The caller holds the row lock.

    Every writer (Customer send, team reply, Agent reply, fallback, system line) goes through
    here, so all of them number, sort, and announce a Message the same way.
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
