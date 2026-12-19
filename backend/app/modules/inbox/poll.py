# The Conversation poll (story 4.2, 4.4; AD-7): "what changed since my cursor?".
# ONE module for both callers, so "cheap polls" is read in one place:
# - poll_chat: the Chat Page (a visitor, found by cookie and slug).
# - poll_for_member: one open Conversation in the Inbox (a logged-in team member).
#
# Both have the same two paths:
# - Fast: the cursor's version still equals the Redis version -> "no change". No Postgres.
# - Slow: Postgres reads the Messages and builds the snapshot (poll_conversation).
#
# The one rule both fast paths share lives in _unchanged: a cursor's Business id is only a
# CLAIM. The caller first proves which Business this poll is for, and the version key is built
# from that PROVEN Business, never from the cursor alone (AD-3).
# Redis down at any step -> 503 (fail closed, like the limiters).
#
# What changes the version: every write that changes what a poll can show calls
# core/versions.mark_conversation_changed (inbox: Messages, state, delete; bookings: a Booking
# on a chat). The poll limits stay with each caller: they count different things.
import uuid

import redis
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.rate_limit import AttemptLimiter
from app.core.redis_client import get_redis
from app.core.tenancy import current_business_id, tenant_scope
from app.core.versions import read_or_seed_version, read_version
from app.modules.accounts import service as accounts_service
from app.modules.accounts.schemas import Actor, Permission
from app.modules.bookings import service as bookings_service
from app.modules.business.dependencies import chat_business_scope
from app.modules.inbox import conversation as lifecycle
from app.modules.inbox import service
from app.modules.inbox.models import Conversation
from app.modules.inbox.repository import ConversationRepository, MessageRepository
from app.modules.inbox.schemas import ChatCursor, ChatPollOut, ChatSnapshot
from app.modules.inbox.webchat import WebchatChannel

# Chat Page poll limit (AR-12): an open Chat Page polls 12 times a minute, so 600 is many tabs
# behind one carrier IP. Per IP only, no per-Conversation poll limit: a poll writes nothing,
# and NFR-5's per-Conversation limit is on sends (story 4.1).
CHAT_POLL_IP_LIMIT = 600
CHAT_POLL_WINDOW_SECONDS = 60


class TooManyPolls(AppError):
    def __init__(self, retry_after: int):
        super().__init__(
            code="too_many_polls",
            message="Too many requests. Please wait a minute.",
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )


def _unchanged(proven_business_id: uuid.UUID, conversation_id: uuid.UUID, cursor: ChatCursor | None) -> bool:
    """True when the cursor still matches this Conversation's version: the fast "no change".

    proven_business_id: the Business the CALLER proved (a Redis map entry, or the logged-in
    member). A cursor from any other Business is never "unchanged". A missing version (Redis
    lost it) is never "unchanged" either: the slow path seeds a new one.
    """
    if cursor is None or cursor.business_id != proven_business_id:
        return False
    try:
        return read_version(proven_business_id, conversation_id) == cursor.version
    except redis.RedisError as error:
        raise service.chat_unavailable() from error


def _no_change(cursor: ChatCursor) -> ChatPollOut:
    return ChatPollOut(changed=False, messages=[], snapshot=None, cursor=cursor.format())


def poll_conversation(session: Session, conversation: Conversation | None, after_seq: int) -> ChatPollOut:
    """The slow path: a Conversation's Messages after after_seq, a snapshot, and a new cursor.

    Channel-neutral: the caller finds the Conversation, or passes None before the first
    Message. Writes nothing to Postgres (AD-5). Run inside the tenant scope.
    """
    if conversation is None:
        return ChatPollOut(changed=True, messages=[], snapshot=None, cursor=None)
    business_id = current_business_id()
    # The order rule (core/versions.py): the version FIRST, then the Messages. A send that
    # commits in between leaves us with an older version, so the next poll reads again.
    try:
        version = read_or_seed_version(business_id, conversation.id)
    except redis.RedisError as error:
        raise service.chat_unavailable() from error
    # Read the row AGAIN, after the version (story 4.4). The caller loaded it earlier; a
    # take-over that committed in between would give an OLD state with a NEW version, and
    # every later poll would then say "no change" while the screen shows the wrong state.
    session.refresh(conversation)
    messages = MessageRepository(session)
    # reply_pending BEFORE the Messages (story 6.1): an Agent reply that commits in between is
    # then in the Messages while pending still says true, never "not pending" without the
    # reply. The page then polls fast once more and gets both right.
    pending = lifecycle.reply_pending(conversation.state, messages.newest_seqs(conversation.id))
    rows = messages.list_after(conversation.id, after_seq)
    # Read after the version too: a Request that commits later bumps it, so the next poll reads again.
    # Only this booking round's Booking (issue #125): a new job hides the old Booking card.
    booking = bookings_service.chat_booking(session, conversation.id, conversation.booking_round_started_at)
    # The newest seq we really send. Not conversation.last_seq: that was read by an earlier
    # query and can be older than a row this query saw (each query sees the newest commits).
    # min(): a forged, too-high after_seq comes back down, so new Messages are never hidden.
    next_seq = rows[-1].seq if rows else min(after_seq, conversation.last_seq)
    return ChatPollOut(
        changed=True,
        messages=[lifecycle.message_out(row) for row in rows],
        snapshot=ChatSnapshot(
            conversation_state=conversation.state,
            reply_pending=pending,
            booking=booking,
        ),
        cursor=ChatCursor(business_id=business_id, after_seq=next_seq, version=version).format(),
    )


def poll_chat(session: Session, chat_slug: str, token: str | None, cursor: str | None, ip: str) -> ChatPollOut:
    """This browser's chat on this Chat Page: what changed since the cursor.

    token: the visitor cookie's token, or None for a browser we do not know yet (it has no chat).
    cursor: the last answer's cursor, or None. A cursor we did not make counts as None.
    Raises NotFound (404) for an unknown slug, TooManyPolls (429), or 503 if Redis is down.
    """
    try:
        return _poll_chat(session, chat_slug, token, ChatCursor.parse(cursor), ip)
    except redis.RedisError as error:
        raise service.chat_unavailable() from error


def _poll_chat(session: Session, chat_slug: str, token: str | None, parsed: ChatCursor | None, ip: str) -> ChatPollOut:
    slug = chat_slug.lower()  # slugs are lower case; the map stores this form
    channel = WebchatChannel(token) if token is not None else None
    counted = False

    # The fast path: Redis only. A map entry is the proof: only the slug's own slow path
    # writes one. So the poll is counted only after that proof (a forged Business id never
    # gets a counter in Redis).
    if parsed is not None and channel is not None:
        conversation_id = channel.cached_conversation(parsed.business_id, slug)
        if conversation_id is not None:
            with tenant_scope(parsed.business_id):
                _count_chat_poll(parsed.business_id, ip)
                counted = True
                if _unchanged(parsed.business_id, conversation_id, parsed):
                    return _no_change(parsed)

    # The slow path: Postgres. A bad or unknown slug is a 404 here.
    with chat_business_scope(session, chat_slug) as business:
        if not counted:  # a counted fast path proved this same Business: count once only
            _count_chat_poll(business.business_id, ip)
        # A cursor from another Business (the cookie is shared by every slug) starts at 0.
        after_seq = parsed.after_seq if parsed is not None and parsed.business_id == business.business_id else 0
        conversation = channel.find_conversation(session) if channel is not None else None
        answer = poll_conversation(session, conversation, after_seq)
        if channel is not None and conversation is not None:
            channel.remember_conversation(slug, conversation.id)  # the next poll can be fast
        return answer


def _count_chat_poll(business_id: uuid.UUID, ip: str) -> None:
    """One poll against the per-IP limit, per Business (count first, like the send limit)."""
    limiter = AttemptLimiter(
        get_redis(), "chat_poll:ip", CHAT_POLL_IP_LIMIT, CHAT_POLL_WINDOW_SECONDS, service.CHAT_UNAVAILABLE
    )
    wait = limiter.hit(f"{business_id}:{ip}")
    if wait is not None:
        raise TooManyPolls(retry_after=wait)


def poll_for_member(session: Session, actor: Actor, conversation_id: uuid.UUID, cursor: str | None) -> ChatPollOut:
    """One open Conversation in the Inbox: what changed since the cursor (same shape as the
    Chat Page poll). Writes nothing to Postgres.

    The proof is the logged-in member's Business. A version key exists only for a Conversation
    that its own Business has polled or changed, so another Business's id never matches on the
    fast path and goes on to the slow path's 404.
    """
    accounts_service.require_roles(actor, Permission.USE_INBOX_AND_BOOKINGS)
    parsed = ChatCursor.parse(cursor)
    if _unchanged(actor.business_id, conversation_id, parsed):
        return _no_change(parsed)
    # Slow path: Postgres. get_or_raise hides other Businesses' rows: a 404 for them.
    conversation = ConversationRepository(session).get_or_raise(conversation_id)
    ours = parsed is not None and parsed.business_id == actor.business_id
    return poll_conversation(session, conversation, parsed.after_seq if ours else 0)
