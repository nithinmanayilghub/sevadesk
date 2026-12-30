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
# Booking Requests (story 6.8, FR-25), Owner and Staff. 409 = no longer a live request (or the
# time or Technician is taken); the Customer is told the decision on the Chat Page.
# - GET  /api/v1/inbox/conversations/{id}/booking-request: the card, or null.
# - POST /api/v1/inbox/booking-requests/{id}/confirm | change | decline
#
# The Calendar (story 5.4, FR-26), every Role (a Technician-only User gets only their own jobs):
# - GET /api/v1/calendar?view=day|week&day=YYYY-MM-DD: the jobs, with Customer names and phones.
#
# The Jobs page (Story 9.1, FR-32), every Role, only the asker's OWN jobs:
# - GET /api/v1/jobs: today, the next 7 days, and every older job still confirmed.
# - POST /api/v1/jobs/{booking_id}/steps: On the way, Started or Done (Story 9.2, FR-33).
# - POST /api/v1/bookings/{booking_id}/complete: Owner and Staff mark a job as done (FR-27).
# Both also tell the Customer in the chat (Story 9.3, FR-34), so they are here, not in bookings.
import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response

from app.core.client_ip import client_ip
from app.core.db import SessionDep
from app.core.errors import ErrorEnvelope
from app.core.jobs import job_context
from app.core.tokens import new_token
from app.modules.accounts.dependencies import ActorDep
from app.modules.bookings.schemas import BookingOut, CalendarOut, CalendarView, JobsOut, JobStepOut
from app.modules.business.dependencies import ChatBusinessDep
from app.modules.inbox import poll, reply_dispatch, service
from app.modules.inbox.conversation import ReplyJob
from app.modules.inbox.schemas import (
    BookingRequestCard,
    ChatPollOut,
    ChatSendIn,
    ConversationBookingIn,
    ConversationStateOut,
    CustomerOut,
    InboxPage,
    JobStepIn,
    MessageOut,
    NeedsHumanCount,
    PhoneBookingIn,
    RequestChangeIn,
    RequestConfirmIn,
    RequestDeclineIn,
    SendMessageIn,
)
from app.modules.inbox.webchat import VisitorTokenCookie, WebchatChannel, set_visitor_cookie, usable_token

router = APIRouter(prefix="/api/v1")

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
    body: ChatSendIn,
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
    message, job = service.receive_message(session, WebchatChannel(token), body, client_ip(request))
    _enqueue_reply(background_tasks, job)
    return message


def _enqueue_reply(background_tasks: BackgroundTasks, job: ReplyJob | None) -> None:
    """Ask the worker for an Agent reply (story 6.1, AR-12). A background task runs after the
    response is sent, so after the commit (AD-15): the worker never looks for a Message that
    is not saved yet. job_context() runs NOW, inside the request, to capture its trace."""
    if job is not None:
        background_tasks.add_task(reply_dispatch.send, job, job_context())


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


# The Jobs page (Story 9.1, FR-32). It takes no person's id: "own" always means the Actor.
@router.get(
    "/jobs",
    operation_id="get_jobs",
    responses={401: _ERROR, 403: _ERROR},
)
def get_jobs(session: SessionDep, actor: ActorDep) -> JobsOut:
    return service.own_jobs(session, actor)


# One tap on a job (Story 9.2, FR-33). 404 = not the Actor's own job, for every Role. 409 = this
# step is not possible now; the message says why. The same tap twice is a 200 both times.
@router.post(
    "/jobs/{booking_id}/steps",
    operation_id="save_job_step",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 409: _ERROR, 422: _ERROR},
)
def save_job_step(booking_id: uuid.UUID, body: JobStepIn, session: SessionDep, actor: ActorDep) -> JobStepOut:
    return service.save_job_step(session, actor, booking_id, body.step)


@router.post(
    "/bookings/{booking_id}/complete",
    operation_id="complete_booking",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 409: _ERROR, 422: _ERROR},
)
def complete_booking(booking_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> BookingOut:
    return service.complete_booking(session, actor, booking_id)


# Booking Requests (story 6.8, FR-25). Here, not in bookings: inbox adds the Customer facts to the
# card and tells the Customer the decision (bookings never imports inbox).
@router.get(
    "/inbox/conversations/{conversation_id}/booking-request",
    operation_id="get_booking_request",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 422: _ERROR},
)
def get_booking_request(conversation_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> BookingRequestCard | None:
    return service.booking_request_card(session, actor, conversation_id)


@router.post(
    "/inbox/booking-requests/{booking_id}/confirm",
    operation_id="confirm_booking_request",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 409: _ERROR, 422: _ERROR},
)
def confirm_booking_request(
    booking_id: uuid.UUID, body: RequestConfirmIn, session: SessionDep, actor: ActorDep
) -> BookingOut:
    return service.confirm_request(session, actor, booking_id, body)


@router.post(
    "/inbox/booking-requests/{booking_id}/change",
    operation_id="change_booking_request",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 409: _ERROR, 422: _ERROR},
)
def change_booking_request(
    booking_id: uuid.UUID, body: RequestChangeIn, session: SessionDep, actor: ActorDep
) -> BookingOut:
    return service.change_request(session, actor, booking_id, body)


@router.post(
    "/inbox/booking-requests/{booking_id}/decline",
    operation_id="decline_booking_request",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 409: _ERROR, 422: _ERROR},
)
def decline_booking_request(
    booking_id: uuid.UUID, body: RequestDeclineIn, session: SessionDep, actor: ActorDep
) -> BookingOut:
    return service.decline_request(session, actor, booking_id, body)
