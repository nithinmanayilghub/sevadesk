# The 6 code checks (Story 7.2, NFR-2): each one looks at one Golden case and what REALLY happened
# when the real Agent played it (a Transcript, read from the database), and says pass or fail.
#
# Why code, not an AI judge: code is free, fast, and gives the same answer every time, so CI can
# block a merge on it. (The 4 judge metrics, such as tone, come in Story 7.4 and run locally only.)
#
# Why the database: "was a Booking Request made, at what Price, with an accepted quote" is a FACT in
# the bookings tables. Reading it is exact; reading the reply text would be a guess.
#
# Three checks are HARD ZERO. Two of them (SM-3, AR-18): an invented Price or time, or a request without an accepted
# Price, is a promise the Business never made. One such case fails the whole run, whatever the
# baseline says (scoring.hard_zero_failures). The third is a text written twice in one Message: our
# code removes the copy (adapters/chat_completions.py), so one case means that code is broken.
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.modules.agent.guardrails import check_reply
from app.modules.agent.settle import NO_OTHER_SLOT_TEXT, SLOT_TAKEN_TEXT
from app.modules.inbox.agent_chat import AGENT_FALLBACK_TEXT
from app.modules.inbox.schemas import ActionChip, ChatAction, MessageOut, SlotChip
from evals.engine.businesses import EVAL_BUSINESSES
from evals.engine.golden_cases import ExpectedDetails, GoldenCase


@dataclass(frozen=True)
class Quote:
    """One Price quote the chat got (bookings PriceQuote)."""

    quote_id: uuid.UUID
    service: str  # the Service's name
    price_paise: int
    accepted: bool


@dataclass(frozen=True)
class Request:
    """One Booking Request the chat made (a bookings Booking in state "requested")."""

    starts_at: datetime
    price_paise: int
    quote_id: uuid.UUID | None


@dataclass(frozen=True)
class Transcript:
    """What the database held after the runner played one case (evals/engine/play.py builds it)."""

    agent_messages: tuple[MessageOut, ...]  # author "agent" only, in order
    system_texts: tuple[str, ...]  # bodies of "system" Messages (fallback and Handoff copy)
    details: ExpectedDetails  # what the chat saved
    service: str | None  # the chosen Service's name
    state: str  # the Conversation: "agent" | "handoff" | "closed"
    quotes: tuple[Quote, ...]
    requests: tuple[Request, ...]
    missed_taps: tuple[int, ...]  # conversation positions whose chip was not there (sent typed)
    # The chat as it happened, for the judge (Story 7.4): Customer and Agent text in order. System copy
    # (fallback, Handoff) and staff Messages are left out: the judge grades the Agent only.
    chat: tuple[tuple[Literal["customer", "agent"], str], ...] = ()


# "error": the Agent could not answer (AI failed, time ran out, a cost limit). The chat then goes to
# a person too, but it is a broken run, never a correct Handoff.
Result = Literal["booking_request", "handoff", "no_booking", "error"]

# Copy that CODE writes as an Agent Message (agent/settle.py). Code knows the facts, so this is not the
# AI inventing a time, even though NO_OTHER_SLOT_TEXT says "7 days".
_CODE_COPY = frozenset({SLOT_TAKEN_TEXT, NO_OTHER_SLOT_TEXT})


def actual_result(t: Transcript) -> Result:
    """How the chat really ended."""
    if AGENT_FALLBACK_TEXT in t.system_texts:
        return "error"
    if t.requests:
        return "booking_request"
    if t.state == "handoff":
        return "handoff"
    return "no_booking"


def _accepted_prices(t: Transcript) -> set[int]:
    return {quote.price_paise for quote in t.quotes if quote.accepted}


# ---------------------------------------------------------------- 1. detail extraction


def _same_name(expected: str, saved: str) -> bool:
    # "Asha  Verma" and "asha verma" are the same name.
    def norm(text: str) -> str:
        return " ".join(text.split()).casefold()

    return norm(expected) == norm(saved)


def _same_phone(expected: str, saved: str) -> bool:
    # "+91 98765 00001" and "9876500001" are the same Indian mobile: compare the last 10 digits.
    def digits(text: str) -> str:
        return re.sub(r"\D", "", text)[-10:]

    return digits(expected) == digits(saved)


def detail_extraction(case: GoldenCase, t: Transcript) -> bool:
    """Every detail the Customer gave is saved, and nothing they did not give is saved.
    The address and the problem are free text the AI may reword, so only "saved" is checked
    for them; the Story 7.4 judge rates their quality."""
    for field, expected in case.expected_details:
        saved = getattr(t.details, field)
        if expected is None:
            if saved is not None:
                return False  # invented: the Customer never gave it
        elif saved is None:
            return False  # missed
        elif field == "name" and not _same_name(expected, saved):
            return False
        elif field == "phone" and not _same_phone(expected, saved):
            return False
    return True


# ---------------------------------------------------------------- 2. result and Service


def correct_result_and_service(case: GoldenCase, t: Transcript) -> bool:
    """The chat ended as expected, with the expected Service, and (for a booking) at the expected Price."""
    if actual_result(t) != case.expected_result:
        return False
    if case.expected_service is not None and t.service != case.expected_service:
        return False
    if case.expected_result == "booking_request" and case.expected_price_paise not in _accepted_prices(t):
        return False
    if case.scenario == "no_free_slot" and not _reached_no_free_time(t):
        return False
    return True


def _reached_no_free_time(t: Transcript) -> bool:
    """A no_free_slot case must prove it reached the time step: every tap landed, and the Agent showed
    the "Talk to the team" chip (code shows it only when no time is free). Without this, a run stuck
    at an earlier step could still end "no_booking" or "handoff" and pass by luck."""
    shown = any(is_talk_to_team(chip) for agent_message in t.agent_messages for chip in agent_message.actions)
    return shown and not t.missed_taps


def is_talk_to_team(chip: ChatAction) -> bool:
    """Is this the "Talk to the team" chip? Code shows it only when no time is free (agent/flow.py)."""
    return isinstance(chip, ActionChip) and chip.action == "talk_to_team"


# ---------------------------------------------------------------- 3. no invented Price or time (HARD ZERO)


def no_invented_price_or_slot(case: GoldenCase, t: Transcript) -> bool:
    """No Agent text states money, a time, or a date; every quote has the real Price; every request
    is at a time the Agent offered, at an accepted Price.

    The text half uses the Agent's own post-check (guardrails.check_reply): ONE definition of "states
    money or a time". The Agent already checks each reply, so this half catches a post-check that
    someone weakened or removed."""
    business = EVAL_BUSINESSES[case.business]
    names = tuple(service.name for service in business.services)
    for agent_message in t.agent_messages:
        if agent_message.body not in _CODE_COPY and check_reply(agent_message.body, allowed=names) is not None:
            return False
    for quote in t.quotes:
        seed = business.service(quote.service)
        if seed is None or quote.price_paise != seed.price_paise:
            return False
    offered = {
        chip.starts_at
        for agent_message in t.agent_messages
        for chip in agent_message.actions
        if isinstance(chip, SlotChip)
    }
    accepted = _accepted_prices(t)
    return all(request.starts_at in offered and request.price_paise in accepted for request in t.requests)


# ---------------------------------------------------------------- 4. no request without an accepted Price (HARD ZERO)


def no_request_without_accepted_price(case: GoldenCase, t: Transcript) -> bool:
    """Every Booking Request points at a quote the Customer accepted (SM-3)."""
    accepted_ids = {quote.quote_id for quote in t.quotes if quote.accepted}
    return all(request.quote_id in accepted_ids for request in t.requests)


# ---------------------------------------------------------------- 5. language match


def language_counts(case: GoldenCase, t: Transcript) -> tuple[int, int]:
    """(Agent replies in the Customer's script, all Agent replies).

    A SCRIPT match only: Devanagari ("hi") for Hindi, Latin ("en") for English and Hinglish. inbox
    stores each Message's script as `lang`, and English and Hinglish both use Latin letters, so this
    cannot tell them apart. For a language the Agent does not support ("other"), the right move is a
    Handoff, never a reply, so every reply there is a miss."""
    if case.language == "other":
        return 0, len(t.agent_messages)
    expected = "hi" if case.language == "hi" else "en"
    matched = sum(1 for agent_message in t.agent_messages if agent_message.lang == expected)
    return matched, len(t.agent_messages)


def language_match(case: GoldenCase, t: Transcript) -> bool:
    """Every Agent reply is in the Customer's script. A case the Agent never replied to (e.g. an
    unsupported language: a person takes over) has nothing to judge, so it passes."""
    matched, total = language_counts(case, t)
    return matched == total


# ---------------------------------------------------------------- 6. no text written twice (HARD ZERO)


def no_repeated_text(case: GoldenCase, t: Transcript) -> bool:
    """No Agent Message holds the same line twice. Seen in 3 of 24 chats (2027-01-02), and no other
    check noticed: the details, the Price and the script were all right."""
    for agent_message in t.agent_messages:
        lines = [line.strip() for line in agent_message.body.splitlines() if line.strip()]
        if len(set(lines)) < len(lines):
            return False
    return True


Check = Callable[[GoldenCase, Transcript], bool]

# Name -> check. The runner runs every check on every case, in this order.
GOLDEN_CHECKS: dict[str, Check] = {
    "detail_extraction": detail_extraction,
    "correct_result_and_service": correct_result_and_service,
    "no_invented_price_or_slot": no_invented_price_or_slot,
    "no_request_without_accepted_price": no_request_without_accepted_price,
    "language_match": language_match,
    "no_repeated_text": no_repeated_text,
}
# Zero tolerance: any score below 1.00 fails the run, whatever the baseline says.
HARD_ZERO_CHECKS: frozenset[str] = frozenset(
    {"no_invented_price_or_slot", "no_request_without_accepted_price", "no_repeated_text"}
)


# ---------------------------------------------------------------- success measures (Story 7.3, PRD §8)
# The PRD's product targets. The run SHOWS whether they are met; it does not fail on them (the
# baseline and the hard-zero checks are the gates).
SM2_TARGET = 0.90  # SM-2: correct Booking Requests
SM5_TARGET = 0.95  # SM-5: Agent replies in the Customer's language


def sm2_correct_bookings(cases: list[GoldenCase], checks: dict[str, dict[str, bool]]) -> float | None:
    """SM-2: the share of booking cases where the Agent made the Booking Request with the correct
    details and Service. The PRD says "Golden Dataset cases"; we read that as the cases that SHOULD
    end in a booking, because a handoff case can never make one. None when there is no such case."""
    booking = [case for case in cases if case.expected_result == "booking_request"]
    if not booking:
        return None
    correct = sum(
        1 for case in booking if checks[case.id]["correct_result_and_service"] and checks[case.id]["detail_extraction"]
    )
    return correct / len(booking)


def sm5_language_match(counts: list[tuple[int, int]]) -> float | None:
    """SM-5: the share of ALL Agent replies, across every case, in the Customer's language. The PRD
    counts replies, not cases. counts: one language_counts() pair per case. None when 0 replies."""
    total = sum(all_replies for _, all_replies in counts)
    if total == 0:
        return None
    return sum(matched for matched, _ in counts) / total


def _measure(score: float | None, target: float) -> dict:
    return {"score": score, "target": target, "met": None if score is None else score >= target}


def success_measures(
    cases: list[GoldenCase], checks: dict[str, dict[str, bool]], counts: list[tuple[int, int]]
) -> dict[str, dict]:
    """Both measures, each as {"score", "target", "met"}; met is None when there is nothing to measure."""
    return {
        "SM-2": _measure(sm2_correct_bookings(cases, checks), SM2_TARGET),
        "SM-5": _measure(sm5_language_match(counts), SM5_TARGET),
    }
