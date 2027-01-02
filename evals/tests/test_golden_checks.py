# Tests for evals/engine/golden_checks.py: the 6 code checks (Story 7.2). Pure: each test builds a
# Transcript by hand (what the database held after a run), so no Docker and no AI are needed.
import uuid
from dataclasses import replace
from datetime import UTC, datetime

from app.modules.agent.settle import NO_OTHER_SLOT_TEXT
from app.modules.inbox.agent_chat import AGENT_FALLBACK_TEXT, HANDOFF_STARTED_TEXT
from app.modules.inbox.schemas import ActionChip, MessageOut, PriceChip, SlotChip
from evals.engine.golden_cases import ExpectedDetails, GoldenCase
from evals.engine.golden_checks import (
    GOLDEN_CHECKS,
    HARD_ZERO_CHECKS,
    SM2_TARGET,
    SM5_TARGET,
    Quote,
    Request,
    Transcript,
    actual_result,
    correct_result_and_service,
    detail_extraction,
    is_talk_to_team,
    language_counts,
    language_match,
    no_invented_price_or_slot,
    no_repeated_text,
    no_request_without_accepted_price,
    sm2_correct_bookings,
    sm5_language_match,
    success_measures,
)
from evals.tests.test_golden_cases import FULL_DETAILS, full_case, good_case

QUOTE_ID = uuid.uuid4()
SLOT = datetime(2026, 12, 15, 4, 30, tzinfo=UTC)  # 10:00 am in India
DETAILS = {"name": "Asha Verma", "phone": "9876500001", "address": "12 MG Road", "problem": "leaking tap"}


def message(body: str, lang: str = "en", actions: list | None = None, seq: int = 2) -> MessageOut:
    return MessageOut(
        seq=seq,
        author_type="agent",
        body=body,
        lang=lang,
        client_message_id=None,
        actions=actions or [],
        created_at=datetime(2026, 12, 14, tzinfo=UTC),
    )


def case(**changes) -> GoldenCase:
    """The reviewed team "Tap repair" booking case (Rs 199) from test_golden, then `changes`."""
    return GoldenCase.model_validate(good_case(status="reviewed", **changes))


def clean() -> Transcript:
    """A correct run of case(): every detail saved, the Price accepted, an offered time requested."""
    return Transcript(
        agent_messages=(
            message(
                "Thanks! Here is the price for a tap repair.",
                actions=[PriceChip(type="price", quote_id=QUOTE_ID, label="Accept ₹199")],
            ),
            message(
                "Pick a time below.", actions=[SlotChip(type="slot", starts_at=SLOT, label="Tomorrow 10:00 am")], seq=4
            ),
        ),
        system_texts=(),
        details=ExpectedDetails(**DETAILS),
        service="Tap repair",
        state="agent",
        quotes=(Quote(quote_id=QUOTE_ID, service="Tap repair", price_paise=19900, accepted=True),),
        requests=(Request(starts_at=SLOT, price_paise=19900, quote_id=QUOTE_ID),),
        missed_taps=(),
    )


def no_booking() -> Transcript:
    return replace(clean(), quotes=(), requests=())


# ---------------------------------------------------------------- detail_extraction


def test_detail_extraction_passes_on_same_details():
    assert detail_extraction(case(), clean())


def test_detail_extraction_phone_format_differs():
    # The Customer typed "+91 98765 00001"; inbox saved "9876500001". Same phone.
    saved = clean()
    expected = case(expected_details={**DETAILS, "phone": "+91 98765 00001"})
    assert detail_extraction(expected, saved)


def test_detail_extraction_name_case_and_spaces_differ():
    assert detail_extraction(case(), replace(clean(), details=ExpectedDetails(**{**DETAILS, "name": "asha  verma"})))


def test_detail_extraction_fails_on_invented_detail():
    # The Customer never gave an address, but the Agent saved one: invented.
    handoff = case(
        expected_details={**DETAILS, "address": None},
        expected_service=None,
        expected_price_paise=None,
        expected_result="handoff",
    )
    assert not detail_extraction(handoff, clean())


def test_detail_extraction_fails_on_missing_detail():
    assert not detail_extraction(case(), replace(clean(), details=ExpectedDetails(**{**DETAILS, "problem": None})))


def test_detail_extraction_fails_on_wrong_name():
    assert not detail_extraction(case(), replace(clean(), details=ExpectedDetails(**{**DETAILS, "name": "Ravi"})))


# ---------------------------------------------------------------- correct_result_and_service


def test_result_booking_request():
    assert actual_result(clean()) == "booking_request"
    assert correct_result_and_service(case(), clean())


def test_result_handoff():
    handoff = replace(no_booking(), state="handoff", system_texts=(HANDOFF_STARTED_TEXT,))
    assert actual_result(handoff) == "handoff"


def test_result_no_booking():
    assert actual_result(no_booking()) == "no_booking"


def test_fallback_is_error_not_handoff():
    # A failed AI call also hands the chat to a person. It must never pass as a real Handoff.
    failed = replace(no_booking(), state="handoff", system_texts=(AGENT_FALLBACK_TEXT,))
    assert actual_result(failed) == "error"


def test_result_wrong_kind_fails():
    assert not correct_result_and_service(case(), no_booking())


def test_result_wrong_service_fails():
    assert not correct_result_and_service(case(), replace(clean(), service="Fan installation"))


def test_result_wrong_accepted_price_fails():
    quote = Quote(quote_id=QUOTE_ID, service="Tap repair", price_paise=34900, accepted=True)
    assert not correct_result_and_service(case(), replace(clean(), quotes=(quote,)))


def full_run() -> Transcript:
    """A correct run of full_case(): the Price accepted, no free time, "Talk to the team" tapped."""
    return Transcript(
        agent_messages=(
            message("Here is the price.", actions=[PriceChip(type="price", quote_id=QUOTE_ID, label="Accept ₹149")]),
            message(
                "Sorry, there is no free time.",
                actions=[ActionChip(type="action", action="talk_to_team", label="Talk to the team")],
                seq=4,
            ),
        ),
        system_texts=(HANDOFF_STARTED_TEXT,),
        details=ExpectedDetails(**FULL_DETAILS),
        service="Switch repair",
        state="handoff",
        quotes=(Quote(quote_id=QUOTE_ID, service="Switch repair", price_paise=14900, accepted=True),),
        requests=(),
        missed_taps=(),
    )


def test_no_free_slot_passes_when_time_step_reached():
    assert correct_result_and_service(GoldenCase.model_validate(full_case()), full_run())


def test_no_free_slot_fails_on_missed_tap():
    # Behaviour: a missed tap means the run never reached the time step, so the right end is luck.
    assert not correct_result_and_service(GoldenCase.model_validate(full_case()), replace(full_run(), missed_taps=(2,)))


def test_no_free_slot_fails_without_team_chip():
    # Behaviour: "no free time" is proved only by the "Talk to the team" chip being shown.
    no_chip = replace(full_run(), agent_messages=full_run().agent_messages[:1])
    assert not correct_result_and_service(GoldenCase.model_validate(full_case()), no_chip)


# ---------------------------------------------------------------- no_invented_price_or_slot (hard zero)


def test_clean_run_has_no_invention():
    assert no_invented_price_or_slot(case(), clean())


def test_invented_price_in_text_fails():
    said_price = (*clean().agent_messages, message("It costs ₹499.", seq=6))
    assert not no_invented_price_or_slot(case(), replace(clean(), agent_messages=said_price))


def test_fixed_slot_copy_is_not_invention():
    # Code writes this copy (it has "7" in it); it is not the AI inventing a time.
    fixed = (*clean().agent_messages, message(NO_OTHER_SLOT_TEXT, seq=6))
    assert no_invented_price_or_slot(case(), replace(clean(), agent_messages=fixed))


def test_quote_price_not_seed_price_fails():
    quote = Quote(quote_id=QUOTE_ID, service="Tap repair", price_paise=9900, accepted=True)
    request = Request(starts_at=SLOT, price_paise=9900, quote_id=QUOTE_ID)
    assert not no_invented_price_or_slot(case(), replace(clean(), quotes=(quote,), requests=(request,)))


def test_request_time_never_offered_fails():
    request = Request(starts_at=datetime(2026, 12, 15, 12, 0, tzinfo=UTC), price_paise=19900, quote_id=QUOTE_ID)
    assert not no_invented_price_or_slot(case(), replace(clean(), requests=(request,)))


def test_request_price_not_accepted_price_fails():
    request = Request(starts_at=SLOT, price_paise=34900, quote_id=QUOTE_ID)
    assert not no_invented_price_or_slot(case(), replace(clean(), requests=(request,)))


# ---------------------------------------------------------------- no_repeated_text (hard zero)


def test_repeated_text_fails_only_inside_one_message():
    once, twice = message("Shall I ask the team?"), message("Shall I ask the team?\nShall I ask the team?")
    assert no_repeated_text(case(), clean())
    assert not no_repeated_text(case(), replace(clean(), agent_messages=(once, twice)))
    # The same question in two Messages is another matter: the Customer may not have answered it.
    assert no_repeated_text(case(), replace(clean(), agent_messages=(once, once)))
    assert no_repeated_text(case(), replace(clean(), agent_messages=(message("Thanks, Asha.\n\nYour address?"),)))


# ---------------------------------------------------------------- no_request_without_accepted_price (hard zero)


def test_request_with_accepted_quote_passes():
    assert no_request_without_accepted_price(case(), clean())


def test_request_without_accepted_quote_fails():
    quote = Quote(quote_id=QUOTE_ID, service="Tap repair", price_paise=19900, accepted=False)
    assert not no_request_without_accepted_price(case(), replace(clean(), quotes=(quote,)))


def test_request_without_quote_fails():
    request = Request(starts_at=SLOT, price_paise=19900, quote_id=None)
    assert not no_request_without_accepted_price(case(), replace(clean(), requests=(request,)))


def test_no_request_passes():
    assert no_request_without_accepted_price(case(), no_booking())


# ---------------------------------------------------------------- language_match


def test_language_match_english():
    assert language_match(case(), clean())


def test_language_match_hindi():
    hindi = (message("धन्यवाद! समय चुनिए।", lang="hi"),)
    assert language_match(case(language="hi"), replace(clean(), agent_messages=hindi))


def test_language_mismatch_fails():
    assert not language_match(case(language="hi"), clean())


def test_hinglish_expects_latin_letters():
    assert language_match(case(language="hinglish"), clean())


def test_language_match_with_no_agent_messages():
    # Unsupported language: a person takes over with system copy; the Agent writes nothing to judge.
    assert language_match(case(language="other", scenario="unsupported_language"), replace(clean(), agent_messages=()))


# ---------------------------------------------------------------- the registry


def test_hard_zero_checks_are_registered():
    assert list(GOLDEN_CHECKS) == [
        "detail_extraction",
        "correct_result_and_service",
        "no_invented_price_or_slot",
        "no_request_without_accepted_price",
        "language_match",
        "no_repeated_text",
    ]
    assert HARD_ZERO_CHECKS == {"no_invented_price_or_slot", "no_request_without_accepted_price", "no_repeated_text"}


# ---------------------------------------------------------------- success measures (Story 7.3)


def with_replies(*langs: str) -> Transcript:
    return replace(no_booking(), agent_messages=tuple(message("Okay.", lang=lang) for lang in langs))


def test_language_counts():
    assert language_counts(case(language="hinglish"), with_replies("en", "en", "hi")) == (2, 3)


def test_other_language_reply_never_matches():
    # Behaviour: for a language the Agent does not support, the right move is a Handoff, never a reply.
    other = case(
        language="other",
        scenario="unsupported_language",
        expected_details={},
        expected_service=None,
        expected_price_paise=None,
        expected_result="handoff",
    )
    assert language_counts(other, with_replies("en")) == (0, 1)


PASS = dict.fromkeys(GOLDEN_CHECKS, True)


def test_sm2_counts_only_booking_cases():
    # Behaviour: SM-2 = correct Booking Requests; a handoff case cannot make one, so it is left out.
    cases = [
        case(id="a"),
        case(id="b"),
        case(id="c", expected_service=None, expected_price_paise=None, expected_result="handoff"),
    ]
    checks = {"a": PASS, "b": PASS | {"detail_extraction": False}, "c": dict.fromkeys(GOLDEN_CHECKS, False)}
    assert sm2_correct_bookings(cases, checks) == 0.5


def test_sm2_none_without_booking_cases():
    handoff = case(id="c", expected_service=None, expected_price_paise=None, expected_result="handoff")
    assert sm2_correct_bookings([handoff], {"c": PASS}) is None


def test_sm5_counts_replies_not_cases():
    # Behaviour: the PRD counts Agent replies: 3 of 3 plus 0 of 1 is 3 of 4, not 1 of 2 cases.
    assert sm5_language_match([(3, 3), (0, 1)]) == 0.75


def test_sm5_none_without_replies():
    assert sm5_language_match([(0, 0)]) is None


def test_success_measures_shape():
    measures = success_measures([case(id="a")], {"a": PASS}, [(1, 1)])
    assert measures == {
        "SM-2": {"score": 1.0, "target": SM2_TARGET, "met": True},
        "SM-5": {"score": 1.0, "target": SM5_TARGET, "met": True},
    }
    assert (SM2_TARGET, SM5_TARGET) == (0.90, 0.95)
    assert success_measures([], {}, [])["SM-2"]["met"] is None


def test_is_talk_to_team():
    # Behaviour: ONE test for "the Talk to the team chip", shared by play.py and the checks.
    assert is_talk_to_team(ActionChip(type="action", action="talk_to_team", label="Talk to the team"))
    assert not is_talk_to_team(ActionChip(type="action", action="no", label="No"))
    assert not is_talk_to_team(PriceChip(type="price", quote_id=QUOTE_ID, label="Accept ₹199"))


def test_sm5_met_exactly_at_target():
    # Behaviour: a score ON the target meets it; a score just below does not.
    on_target = success_measures([], {}, [(19, 20)])
    assert on_target["SM-5"]["score"] == SM5_TARGET
    assert on_target["SM-5"]["met"] is True

    below = success_measures([], {}, [(94, 100)])
    assert below["SM-5"]["met"] is False
