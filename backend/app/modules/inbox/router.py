# HTTP routes of the inbox module (story 4.1, FR-15).
# - GET  /api/v1/chat/{chat_slug}/messages?cursor=…: the poll (story 4.2, AD-7). Only the
#   Messages after the cursor, a snapshot, and a new cursor.
# - POST /api/v1/chat/{chat_slug}/messages: send one Message. In an `agent` chat it also asks
#   the worker for an Agent reply, after the commit (story 6.1).
#
# Both are public: no ActorDep. The slug picks the Business (AD-3 b) and the visitor cookie
# picks the chat (AD-16). Neither takes a conversation_id (AR-10).
#
# Both polls (chat and Inbox thread) live in poll.py. This file only reads the HTTP facts.
#
# Logged-in Inbox routes (story 4.3), for Owner and Staff (the Role check is in service.py):
# - GET /api/v1/inbox/conversations?cursor=…&limit=…: one page of the Inbox list (FR-23).
# - GET /api/v1/inbox/needs-human-count: the red number on the Inbox tab (UX-DR16).
# Both count against one per-member poll limit (AD-7) before any of their own queries.
#
# One open Conversation (story 4.4, FR-21, FR-24). An id from another Business is a 404.
# - GET  /api/v1/inbox/conversations/{id}/messages?cursor=…: the thread poll (counted too).
# - POST /api/v1/inbox/conversations/{id}/messages: a team reply; it starts a Handoff.
# - POST /api/v1/inbox/conversations/{id}/take-over and …/give-back: the Handoff bar.
#
# The Customer detail sheet (story 4.5, NFR-8), Owner only (the Role check is in service.py):
# - GET    /api/v1/inbox/conversations/{id}/customer: the Customer of this chat, with counts.
# - DELETE /api/v1/inbox/customers/{id}: delete the Customer and all their chats (204).
#
# Bookings made by the team (story 5.2, FR-27), Owner and Staff. 409 = the time is taken.
# - POST /api/v1/inbox/phone-bookings: for a Customer who phoned (found or made by phone).
# - POST /api/v1/inbox/conversations/{id}/bookings: from a chat (any state), for its Customer.
#
# The Calendar (story 5.4, FR-26), every Role (a Technician-only User gets only their own jobs):
# - GET /api/v1/calendar?view=day|week&day=YYYY-MM-DD: the jobs, with Customer names and phones.
import asyncio
import logging
import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response
from opentelemetry import trace
from saq.job import TERMINAL_STATUSES
from sqlalchemy.orm import Session

from app.core import jobs
from app.core.client_ip import client_ip
from app.core.db import SessionDep, get_engine
from app.core.errors import ErrorEnvelope
from app.core.jobs import AGENT_REPLY_GUARD_JOB, AGENT_REPLY_JOB, enqueue, job_context
from app.core.tenancy import tenant_scope
from app.core.tokens import new_token
from app.modules.accounts.dependencies import ActorDep
from app.modules.bookings.schemas import BookingOut, CalendarOut, CalendarView
from app.modules.business.dependencies import ChatBusinessDep
from app.modules.inbox import poll, service
from app.modules.inbox.schemas import (
    ChatPollOut,
    ConversationBookingIn,
    ConversationStateOut,
    CustomerOut,
    InboxPage,
    MessageOut,
    NeedsHumanCount,
    PhoneBookingIn,
    SendMessageIn,
)
from app.modules.inbox.webchat import VisitorTokenCookie, WebchatChannel, set_visitor_cookie, usable_token

router = APIRouter(prefix="/api/v1")
logger = logging.getLogger(__name__)

# Listed so the OpenAPI schema (and so the frontend types) know the error shape.
_ERROR = {"model": ErrorEnvelope}


def _visitor_token(cookie: str | None, response: Response) -> str:
    """The browser's token. A first visit (or a cookie we did not make) gets a new one.

    Only the cookie is set here, never a database row: a GET must not change data (AD-5).
    The visitor_tokens row is written by the first send.
    """
    token = usable_token(cookie)
    if token is None:
        token = new_token()
        set_visitor_cookie(response, token)
    return token


@router.get(
    "/chat/{chat_slug}/messages",
    operation_id="list_chat_messages",
    responses={404: _ERROR, 429: _ERROR, 503: _ERROR},
)
def list_chat_messages(
    chat_slug: str,
    request: Request,
    response: Response,
    session: SessionDep,
    cookie: VisitorTokenCookie = None,
    cursor: Annotated[str | None, Query(max_length=128)] = None,
) -> ChatPollOut:
    # No ChatBusinessDep here: a dependency would query Postgres before this code runs.
    # SessionDep is lazy: it opens no database connection until the first query.
    token = usable_token(cookie)
    if token is None:
        # A first visit gets its cookie now. It has no chat yet, so the poll needs no token.
        set_visitor_cookie(response, new_token())
    return poll.poll_chat(session, chat_slug, token, cursor, client_ip(request))


@router.post(
    "/chat/{chat_slug}/messages",
    status_code=201,
    operation_id="send_chat_message",
    responses={404: _ERROR, 422: _ERROR, 429: _ERROR, 503: _ERROR},
)
def send_chat_message(
    body: SendMessageIn,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    session: SessionDep,
    business: ChatBusinessDep,
    cookie: VisitorTokenCookie = None,
) -> MessageOut:
    # Count per IP first, before any database work (the IP is an HTTP fact, so it is counted here).
    wait = service.chat_send_ip_limiter().hit(f"{business.business_id}:{client_ip(request)}")
    if wait is not None:
        raise service.TooManyMessages(retry_after=wait)
    token = _visitor_token(cookie, response)
    # Set the cookie again on each send, so a regular Customer's 365 days start again.
    # Only a send does this: a GET still changes nothing it does not have to.
    set_visitor_cookie(response, token)
    message, job = service.receive_message(session, WebchatChannel(token), body)
    _enqueue_reply(background_tasks, job)
    return message


def _enqueue_reply(background_tasks: BackgroundTasks, job: service.ReplyJob | None) -> None:
    """Ask the worker for an Agent reply (story 6.1, AR-12). A background task runs after the
    response is sent, so after the commit (AD-15): the worker never looks for a Message that
    is not saved yet. job_context() runs NOW, inside the request, to capture its trace."""
    if job is not None:
        background_tasks.add_task(_send_reply_job, job, job_context())


async def _send_reply_job(job: service.ReplyJob, context: dict) -> None:
    """Send the reply job and its guard (story 6.2). Runs after the response is sent."""
    queue = jobs.get_queue()
    # 1. Replace a guard still waiting for this key (a give-back of an old Message): SAQ would
    #    ignore the new one, and the old one could fire in the middle of the new turn.
    try:
        old_guard = await queue.job(job.guard_key())
        if old_guard is not None and old_guard.status not in TERMINAL_STATUSES:
            await queue.abort(old_guard, "replaced")  # also frees the key for step 3
    except Exception:
        logger.exception("guard replace failed")  # the old guard's fallback check still holds
    # 2. The reply job. 3. Its guard, 25 s later.
    sent = await enqueue(AGENT_REPLY_JOB, **job.enqueue_kwargs(), **context)
    await enqueue(AGENT_REPLY_GUARD_JOB, **job.guard_enqueue_kwargs(), **context)
    # 4. The reply job was lost (a short Valkey blip), so no reply will come: fall back now.
    #    Known limit: if Valkey is fully down, the page may not see it until a reload (the
    #    version bump needs Valkey too). A send cannot get here then: the rate limit fails closed.
    if not sent:
        await asyncio.to_thread(_save_fallback_now, job)


def _save_fallback_now(job: service.ReplyJob) -> None:
    # This background task is an entry point, so it owns its transaction (AD-15).
    with tenant_scope(job.business_id), Session(get_engine()) as session, session.begin():
        saved = service.save_fallback_reply(session, job.conversation_id, job.seq)
    if saved is not None:
        # The same log line and span event as agent.reply.fallback_if_still_owed. Copied, not
        # called: inbox must not import agent (AD-2).
        logger.warning("agent fallback saved", extra={"seq": job.seq, "reason": "enqueue_lost"})
        trace.get_current_span().add_event("agent.fallback", {"reason": "enqueue_lost"})


@router.get(
    "/inbox/conversations",
    operation_id="list_inbox_conversations",
    responses={401: _ERROR, 403: _ERROR, 422: _ERROR, 429: _ERROR, 503: _ERROR},
)
def list_inbox_conversations(
    session: SessionDep,
    actor: ActorDep,
    cursor: Annotated[str | None, Query(max_length=128)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = service.INBOX_PAGE_SIZE,
) -> InboxPage:
    service.count_inbox_poll(actor)  # the poll limit first, before the service's queries
    return service.list_inbox(session, actor, cursor, limit)


@router.get(
    "/inbox/needs-human-count",
    operation_id="count_needs_human",
    responses={401: _ERROR, 403: _ERROR, 429: _ERROR, 503: _ERROR},
)
def count_needs_human(session: SessionDep, actor: ActorDep) -> NeedsHumanCount:
    service.count_inbox_poll(actor)
    return service.count_needs_human(session, actor)


@router.get(
    "/inbox/conversations/{conversation_id}/messages",
    operation_id="poll_inbox_conversation",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 422: _ERROR, 429: _ERROR, 503: _ERROR},
)
def poll_inbox_conversation(
    conversation_id: uuid.UUID,
    session: SessionDep,
    actor: ActorDep,
    cursor: Annotated[str | None, Query(max_length=128)] = None,
) -> ChatPollOut:
    service.count_inbox_poll(actor)  # the poll limit first, before the service's queries
    return poll.poll_for_member(session, actor, conversation_id, cursor)


@router.post(
    "/inbox/conversations/{conversation_id}/messages",
    status_code=201,
    operation_id="send_inbox_reply",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 422: _ERROR},
)
def send_inbox_reply(
    conversation_id: uuid.UUID, body: SendMessageIn, session: SessionDep, actor: ActorDep
) -> MessageOut:
    return service.reply(session, actor, conversation_id, body)


@router.post(
    "/inbox/conversations/{conversation_id}/take-over",
    operation_id="take_over_conversation",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 422: _ERROR},
)
def take_over_conversation(conversation_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> ConversationStateOut:
    return service.take_over(session, actor, conversation_id)


@router.post(
    "/inbox/conversations/{conversation_id}/give-back",
    operation_id="give_back_conversation",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 422: _ERROR},
)
def give_back_conversation(
    conversation_id: uuid.UUID, background_tasks: BackgroundTasks, session: SessionDep, actor: ActorDep
) -> ConversationStateOut:
    state, job = service.give_back(session, actor, conversation_id)
    _enqueue_reply(background_tasks, job)  # the Customer wrote during the Handoff: answer now
    return state


@router.get(
    "/inbox/conversations/{conversation_id}/customer",
    operation_id="get_conversation_customer",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 422: _ERROR},
)
def get_conversation_customer(conversation_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> CustomerOut:
    return service.customer_details(session, actor, conversation_id)


@router.delete(
    "/inbox/customers/{customer_id}",
    status_code=204,
    operation_id="delete_customer",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 422: _ERROR},
)
def delete_customer(customer_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> None:
    service.delete_customer(session, actor, customer_id)


@router.post(
    "/inbox/phone-bookings",
    status_code=201,
    operation_id="create_phone_booking",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 409: _ERROR, 422: _ERROR},
)
def create_phone_booking(body: PhoneBookingIn, session: SessionDep, actor: ActorDep) -> BookingOut:
    return service.create_phone_booking(session, actor, body)


@router.post(
    "/inbox/conversations/{conversation_id}/bookings",
    status_code=201,
    operation_id="create_conversation_booking",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 409: _ERROR, 422: _ERROR},
)
def create_conversation_booking(
    conversation_id: uuid.UUID, body: ConversationBookingIn, session: SessionDep, actor: ActorDep
) -> BookingOut:
    return service.create_conversation_booking(session, actor, conversation_id, body)


# The day and week Calendar (story 5.4, FR-26). Here, not in bookings, because inbox gives the
# Customer names (bookings never imports inbox). Every Role may call it; a Technician-only
# User gets only their own jobs (bookings checks both). day: missing = the Business's today.
# The range keeps the date math far from its limits (a far date is a 422, not a crash).
@router.get(
    "/calendar",
    operation_id="get_calendar",
    responses={401: _ERROR, 403: _ERROR, 422: _ERROR},
)
def get_calendar(
    view: CalendarView,
    session: SessionDep,
    actor: ActorDep,
    day: Annotated[date | None, Query(ge=date(2000, 1, 1), le=date(2099, 12, 31))] = None,
) -> CalendarOut:
    return service.calendar(session, actor, view, day)
