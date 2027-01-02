# Tests for evals/engine/play.py and evals/engine/world.py (Story 7.2): a Golden case played through the
# REAL agent loop (reply.answer, the worker's job body) on a seeded test database. Needs Docker.
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.bookings import service as bookings_service
from app.modules.inbox.schemas import ActionChip
from evals.engine.golden_cases import GoldenCase
from evals.engine.golden_checks import GOLDEN_CHECKS, actual_result
from evals.engine.play import play_case
from evals.tests.script_ai import ScriptAI

DETAILS = {"name": "Asha Verma", "phone": "9876500001", "address": "12 MG Road", "problem": "AC not cooling"}


def solo_booking_case(case_id: str = "solo-ac-en-happy", **changes) -> GoldenCase:
    """A reviewed English booking for the solo Business's "AC service" (Rs 499)."""
    case = {
        "id": case_id,
        "status": "reviewed",
        "business": "solo",
        "scenario": "happy_path",
        "language": "en",
        "conversation": [
            {"role": "customer", "text": "Hi, I am Asha Verma, 9876500001, 12 MG Road. My AC is not cooling."},
            {"role": "agent", "text": "Thanks! Here is the price."},
            {"role": "customer", "text": "Accept", "tap": "price"},
            {"role": "agent", "text": "Pick a time."},
            {"role": "customer", "text": "Tomorrow", "tap": "slot"},
        ],
        "expected_details": DETAILS,
        "expected_service": "AC service",
        "expected_price_paise": 49900,
        "expected_result": "booking_request",
    }
    case.update(changes)
    return GoldenCase.model_validate(case)


def booking_ai() -> ScriptAI:
    return ScriptAI(details=DETAILS, service_name="AC service")


def test_world_seeds_every_business(world):
    assert set(world.businesses) == {"solo", "team", "full"}
    assert set(world.businesses["solo"].service_ids) == {"AC service", "AC gas refill"}
    assert set(world.businesses["team"].service_ids) == {"Tap repair", "Fan installation", "Bathroom deep cleaning"}


def test_happy_path_makes_a_request(world):
    # Behaviour: details saved -> Price shown and tapped -> a time tapped -> one Booking Request.
    case = solo_booking_case()
    transcript = play_case(world, case, booking_ai(), index=1)
    assert len(transcript.requests) == 1
    request = transcript.requests[0]
    assert request.price_paise == 49900
    assert [q.accepted for q in transcript.quotes] == [True]
    assert transcript.service == "AC service"
    assert transcript.missed_taps == ()
    assert {name: check(case, transcript) for name, check in GOLDEN_CHECKS.items()} == dict.fromkeys(
        GOLDEN_CHECKS, True
    )


def test_missing_chip_sends_typed_text(world):
    # Behaviour: a tap with no chip on screen (no Agent reply yet) is sent as typed text, and noted.
    conversation = [{"role": "customer", "text": "Accept", "tap": "price"}]
    case = solo_booking_case("solo-early-tap", status="draft", conversation=conversation)
    transcript = play_case(world, case, booking_ai(), index=2)
    assert transcript.missed_taps == (0,)
    assert transcript.requests == ()


def test_hand_off_case(world):
    # Behaviour: the Agent hands the chat to a person; that is a Handoff, not an error.
    case = GoldenCase.model_validate(
        {
            "id": "team-person",
            "status": "reviewed",
            "business": "team",
            "scenario": "asks_for_person",
            "language": "en",
            "conversation": [{"role": "customer", "text": "Please let me talk to a real person."}],
            "expected_details": {},
            "expected_service": None,
            "expected_price_paise": None,
            "expected_result": "handoff",
        }
    )
    transcript = play_case(world, case, ScriptAI(hand_off_on="person"), index=3)
    assert actual_result(transcript) == "handoff"
    assert transcript.agent_messages == ()


def test_cases_do_not_share_a_chat(world):
    # Behaviour: each case is a new visitor, so it starts a new chat with only its own messages.
    first = play_case(world, solo_booking_case("solo-a"), ScriptAI(), index=4)
    second = play_case(world, solo_booking_case("solo-b"), ScriptAI(), index=5)
    assert len(first.agent_messages) == len(second.agent_messages) == 3


# ---------------------------------------------------------------- the full Business (Story 7.3)


def test_full_business_has_no_free_slots(world):
    # Behaviour: open 20 minutes a day, every Service is longer, so no time ever fits.
    full = world.businesses["full"]
    with tenant_scope(full.business_id), Session(get_engine()) as session:
        assert bookings_service.free_slots_for_chat(session, full.service_ids["Switch repair"]) == []


def test_full_business_offers_talk_to_team(world):
    # Behaviour: details, then the Price tapped -> no free time -> only "Talk to the team"; tapping
    # it hands the chat to a person (agent/settle.py), with no Booking Request.
    details = DETAILS | {"problem": "switch sparks"}
    case = GoldenCase.model_validate(
        {
            "id": "full-switch-en-no-slot",
            "status": "reviewed",
            "business": "full",
            "scenario": "no_free_slot",
            "language": "en",
            "conversation": [
                {"role": "customer", "text": "Hi, I am Asha Verma, 9876500001, 12 MG Road. My switch sparks."},
                {"role": "customer", "text": "Accept", "tap": "price"},
                {"role": "customer", "text": "Talk to the team", "tap": "team"},
            ],
            "expected_details": details,
            "expected_service": "Switch repair",
            "expected_price_paise": 14900,
            "expected_result": "handoff",
        }
    )
    transcript = play_case(world, case, ScriptAI(details=details, service_name="Switch repair"), index=6)
    assert transcript.missed_taps == ()
    chips = transcript.agent_messages[-1].actions
    assert [chip.action for chip in chips if isinstance(chip, ActionChip)] == ["talk_to_team"]
    assert transcript.requests == ()
    assert actual_result(transcript) == "handoff"


def test_transcript_chat_is_customer_and_agent_in_order(world):
    # Behaviour (Story 7.4): the judge reads the chat as it happened: Customer and Agent text in order, no system copy.
    case = solo_booking_case("solo-chat-order")
    transcript = play_case(world, case, booking_ai(), index=40)
    assert transcript.chat[0] == ("customer", case.conversation[0].text)
    assert {role for role, _ in transcript.chat} == {"customer", "agent"}
    assert [text for role, text in transcript.chat if role == "agent"] == [m.body for m in transcript.agent_messages]
    assert not set(transcript.system_texts) & {text for _, text in transcript.chat}
