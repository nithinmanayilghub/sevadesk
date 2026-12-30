# The turn's facts (story 6.11, AR-13, AD-8): everything the AI needs to know, read by CODE in the
# job's read-only Transaction 1, before any AI call. Before this story the AI asked for facts with
# tools (list_services, get_working_hours), and each ask cost a full AI call.
#
# Every read goes through a front door (inbox.service, business.service), and only for THIS
# Conversation: never the stored name or chats of a Customer matched by phone (AR-10).
# Services carry an id and a name only, never a Price; open days say open or closed, never times.
# Story 6.5: the open Price quote goes into the flow (for the step and the Price chip only, never
# the prompt), and the chip the Customer tapped goes into the facts (tapped_chip).
# Story 6.6: the chat's newest Booking state and the free times go into the flow (for the step and
# the Slot chips only: the prompt learns only IF times are shown, never which).
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.modules.agent.ai import Turn
from app.modules.agent.flow import BookingFlow, ServiceFact, SlotTime, slot_label
from app.modules.agent.prompts import REPLY_PROMPT
from app.modules.bookings import service as bookings_service
from app.modules.bookings.schemas import JobStep
from app.modules.bookings.service import WEEKDAYS
from app.modules.business import service as business_service
from app.modules.inbox import agent_chat
from app.modules.inbox.schemas import (
    CONFIRMED_PREFIX,
    DECLINED_MARKER,
    PROGRESS_PREFIXES,
    ActionChip,
    ChatAction,
    MessageOut,
    PriceChip,
    SlotChip,
)

# The most characters of chat history the AI sees (on top of inbox's 30-Message limit). It keeps
# the prompt, and so the monthly-budget reserve, small. 8000 characters is about 2000 English tokens.
HISTORY_CHAR_LIMIT = 8000


@dataclass(frozen=True)
class TurnFacts:
    """What the Agent knows at the start of a turn. turns: the capped chat history.
    flow: where the booking stands (agent/flow.py). open_days: (weekday, open).
    tapped_chip: the chip the Customer tapped in this turn's Messages, or None. inbox copied it
    from our own saved reply, so the browser could not forge it. Code acts on it (settle.py)."""

    business_name: str
    turns: list[Turn]
    flow: BookingFlow
    open_days: list[tuple[str, bool]]
    tapped_chip: ChatAction | None = None


def as_turns(history: list[MessageOut]) -> list[Turn]:
    # The Customer on one side; the Agent, a team member, or the system on the other.
    return [Turn("customer" if m.author_type == "customer" else "business", _turn_text(m)) for m in history]


# What the AI reads for a tapped Accept chip (Story 6.5 review). The saved body is the chip's label
# ("Accept ₹499"), which holds the Price: the model must never see it, not even in the history.
TAPPED_ACCEPT_TEXT = "(tapped the Accept button)"
# The same for a tapped Slot chip (Story 6.6 review): its saved body is the label ("Tomorrow 10:00 am"),
# and the model must never see a time, not even in the history.
TAPPED_SLOT_TEXT = "(tapped a time button)"
# The same for the team's decision lines (Story 6.8): "Confirmed: Fan repair, Mon, 30 Nov, 10:00 am."
# holds a time, and a decline holds the team's own words. The AI only needs to know what happened.
TEAM_CONFIRMED_TEXT = "(The team confirmed the booking.)"
TEAM_DECLINED_TEXT = "(The team declined the request.)"
# The same for the lines about the job (Story 9.3). The AI may say what happened, never when the
# technician arrives (FR-20): nobody told us, so it would be a guess. {service} says which job: one
# chat may hold two.
PROGRESS_TEXTS: dict[JobStep, str] = {
    "on_the_way": "({service}: the technician is on the way. The arrival time is not known.)",
    "started": "({service}: the technician started the job.)",
    "done": "({service}: the technician finished the job.)",
}


def _turn_text(message: MessageOut) -> str:
    if message.author_type == "customer" and _price_chip(message) is not None:
        return TAPPED_ACCEPT_TEXT
    if message.author_type == "customer" and any(isinstance(chip, SlotChip) for chip in message.actions):
        return TAPPED_SLOT_TEXT
    if message.is_notice:
        for step, prefix in PROGRESS_PREFIXES.items():
            if message.body.startswith(prefix):
                service = message.body.removeprefix(prefix).removesuffix(".")
                return PROGRESS_TEXTS[step].replace("{service}", service)
    # Only a system line can be a decision line: a Customer may type the same words.
    if message.author_type == "system" and message.body.startswith(CONFIRMED_PREFIX):
        return TEAM_CONFIRMED_TEXT
    if message.author_type == "system" and DECLINED_MARKER in message.body:
        return TEAM_DECLINED_TEXT
    return message.body


def notices_first(history: list[MessageOut]) -> list[MessageOut]:
    """The history with each new notice BEFORE the Customer Messages that still wait for an answer.

    "Check the fan too?", "On the way: ...", "ok": the AI would take the notice for our answer and
    skip the question. So in the open part of the chat (after our last real reply) the notices go
    first, then the Customer's Messages. Nothing is dropped here, and the Customer has the last word.
    (With no real reply before it, a notice comes first of all, and ai.as_chat drops it. The AI still
    knows how far the job is: the prompt's Booking line comes from the Booking itself.)"""
    start = len(history)  # where the open part begins
    while start > 0 and (history[start - 1].author_type == "customer" or history[start - 1].is_notice):
        start -= 1
    # sorted() keeps the order of equal keys. False sorts before True: the notices come first.
    return history[:start] + sorted(history[start:], key=lambda message: not message.is_notice)


def cap_history(turns: list[Turn]) -> list[Turn]:
    """The newest turns whose text fits in HISTORY_CHAR_LIMIT, oldest first. The newest turn is
    always kept, even alone over the limit: it is the Message the Agent must answer."""
    kept: list[Turn] = []
    total = 0
    for turn in reversed(turns):
        total += len(turn.text)
        if kept and total > HISTORY_CHAR_LIMIT:
            break
        kept.append(turn)
    return kept[::-1]


def read_facts(session: Session, conversation_id: uuid.UUID, history: list[MessageOut]) -> TurnFacts:
    """The turn's facts. The caller is in Transaction 1, inside the chat's tenant_scope.
    history: inbox.agent_chat.agent_history's Messages (already at most 30)."""
    today = business_service.business_clock(session).today
    days = [today + timedelta(days=offset) for offset in range(7)]
    history = notices_first(history)  # before anything reads the order (the turns, the tapped chip)
    hours = business_service.open_hours(session, days)
    tapped = tapped_chip(history)
    # "Other times" shows the times after the ones the last reply offered.
    flow = read_flow(session, conversation_id, offered_until(history) if _is_other_times(tapped) else None)
    return TurnFacts(
        business_name=business_service.business_name(session),
        turns=cap_history(as_turns(history)),
        flow=flow,
        open_days=[(WEEKDAYS[day.weekday()], hours[day] is not None) for day in days],
        tapped_chip=tapped,
    )


def read_flow(session: Session, conversation_id: uuid.UUID, after: datetime | None = None) -> BookingFlow:
    """Where this chat's booking stands, read in ONE place (2026-12-10 refactor): the missing
    details, the active Services, the open quote, the newest Booking's state, and (only at step
    slot) the free times. The caller is inside the chat's tenant_scope, in a transaction.
    after: for "Other times", keep only times after it; None for all.

    The chosen Service is read once and feeds both the quote and the times. It may be a Service
    turned off since: inbox's booking_details then lists it as missing again, so the step is
    collect, never slot, and no times are read for it."""
    details = agent_chat.booking_details(session, conversation_id)
    service_id = details.service_id
    # Only this booking round's Booking and quote count (issue #125): a new job in the same chat
    # must not see the old job's Booking or Price.
    since = details.round_started_at
    booking = bookings_service.chat_booking(session, conversation_id, since)
    quote = None if service_id is None else bookings_service.current_quote(session, conversation_id, service_id, since)
    flow = BookingFlow(
        missing=tuple(details.missing),
        services=tuple(ServiceFact(s.service_id, s.name) for s in business_service.list_active_services(session)),
        quote=quote,
        booking_state=None if booking is None else booking.state,
        progress="not_started" if booking is None else booking.progress,
    )
    # The free times, read only at step slot (every detail saved, so the Service is chosen AND still
    # active; an accepted quote; no open Request).
    if flow.step == "slot" and service_id is not None:
        flow = flow.with_slots(_times_with_fallback(session, service_id, after))
    return flow


def free_times(session: Session, conversation_id: uuid.UUID) -> tuple[SlotTime, ...]:
    """All free times now for the chat's chosen Service, or () when none is chosen. settle.py
    reads them after an accept, and after a tapped time was taken (Story 6.6)."""
    service_id = agent_chat.booking_details(session, conversation_id).service_id
    return () if service_id is None else _slot_times(session, service_id, None)


def _times_with_fallback(session: Session, service_id: uuid.UUID, after: datetime | None) -> tuple[SlotTime, ...]:
    times = _slot_times(session, service_id, after)
    if not times and after is not None:
        # Every later time is gone: show the earlier free ones again, never "no free time" while
        # times are free (Story 6.6 review).
        times = _slot_times(session, service_id, None)
    return times


def _slot_times(session: Session, service_id: uuid.UUID, after: datetime | None) -> tuple[SlotTime, ...]:
    """The free times of this Service, soonest first, each with its chip label (Story 6.6).
    after: keep only times that start after it ("Other times"), or None for all.
    The same Slot list a tap is recounted against (bookings._free_slots, AD-9)."""
    clock = business_service.business_clock(session)
    return tuple(
        SlotTime(slot.start, slot_label(slot.start, clock.tz, clock.today))
        for slot in bookings_service.free_slots_for_chat(session, service_id)
        if after is None or slot.start > after
    )


def offered_until(history: list[MessageOut]) -> datetime | None:
    """The latest time in the newest Agent reply that showed Slot chips, or None (Story 6.6).
    "Other times" then shows the times after it."""
    for message in reversed(history):
        times = [chip.starts_at for chip in message.actions if isinstance(chip, SlotChip)]
        if message.author_type == "agent" and times:
            return max(times)
    return None


def _is_other_times(chip: ChatAction | None) -> bool:
    return isinstance(chip, ActionChip) and chip.action == "other_times"


def tapped_chip(history: list[MessageOut]) -> ChatAction | None:
    """The newest chip the Customer tapped in this turn's Messages, or None. Any kind of chip: the
    newest tap wins, so "Accept" then "No" means No.

    This turn answers every Customer Message since the last Business-side Message, so a tap
    followed fast by typed text ("ok") still counts. A tap before a Business-side Message was
    already answered by an older turn, so the search stops there."""
    for message in reversed(history):
        if message.author_type != "customer":
            return None
        if message.actions:
            return message.actions[0]  # inbox saves at most one chip on a Customer Message
    return None


def only_tapped(turns: list[Turn]) -> bool:
    """Did the Customer ONLY tap Accept or a time since our last Message, and type nothing?

    Then code has done the work already (settle.py), and the AI only words the reply. The turn gives
    it no tools: with tools, the model sometimes handed such a Customer to a person."""
    new: list[str] = []
    for turn in reversed(turns):
        if turn.role != "customer":
            break
        new.append(turn.text)
    return bool(new) and all(text in (TAPPED_ACCEPT_TEXT, TAPPED_SLOT_TEXT) for text in new)


def _price_chip(message: MessageOut) -> PriceChip | None:
    """The Accept chip a Customer Message carries (copied by inbox from our own reply), or None."""
    return next((chip for chip in message.actions if isinstance(chip, PriceChip)), None)


def system_prompt(facts: TurnFacts, flow: BookingFlow) -> str:
    """The system prompt for one AI call. flow is passed apart from facts: after a save in this
    turn, the second call must see the NEW flow (story 6.11)."""
    return REPLY_PROMPT.render(
        business_name=facts.business_name,
        **flow.prompt_blanks(),
        open_days=", ".join(f"{day}: {'open' if is_open else 'closed'}" for day, is_open in facts.open_days),
    )
