# Tests for evals/engine/golden_cases.py: the Golden case format (Story 7.1, FR-30).
import json

import pytest
from pydantic import ValidationError

from evals.engine.golden_cases import (
    BadCase,
    GoldenCase,
    ScenarioCard,
    dataset_version,
    load_case,
    load_cases,
    reviewed_cases,
    save_case,
    smoke_cases,
)


def good_case(**changes) -> dict:
    """A valid booking_request case for the team Business's "Tap repair" (Rs 199), then `changes`."""
    case = {
        "id": "team-tap-en-happy",
        "status": "draft",
        "business": "team",
        "scenario": "happy_path",
        "language": "en",
        "conversation": [
            {"role": "customer", "text": "My kitchen tap is leaking. Can someone come tomorrow?"},
            {"role": "agent", "text": "Sure! May I have your name, please?"},
            {"role": "customer", "text": "Accept", "tap": "price"},
            {"role": "customer", "text": "Tomorrow 10:00 am", "tap": "slot"},
        ],
        "expected_details": {
            "name": "Asha Verma",
            "phone": "9876500001",
            "address": "12 MG Road",
            "problem": "leaking tap",
        },
        "expected_service": "Tap repair",
        "expected_price_paise": 19900,
        "expected_result": "booking_request",
    }
    case.update(changes)
    return case


def good_card(**changes) -> dict:
    card = {
        "id": "team-tap-en-happy",
        "business": "team",
        "scenario": "happy_path",
        "service": "Tap repair",
        "language": "en",
        "behavior": "Gives every detail when asked.",
        "expected_result": "booking_request",
    }
    card.update(changes)
    return card


def test_good_case_loads():
    case = GoldenCase.model_validate(good_case())
    assert case.expected_price_paise == 19900


def test_wrong_price_refused():
    # Behaviour: the Price must equal the seed Price, so a case can never hold an invented Price.
    with pytest.raises(ValidationError, match="19900"):
        GoldenCase.model_validate(good_case(expected_price_paise=20000))


def test_service_of_other_business_refused():
    # "AC service" belongs to the solo Business, not the team one.
    with pytest.raises(ValidationError, match="AC service"):
        GoldenCase.model_validate(good_case(expected_service="AC service", expected_price_paise=49900))


def test_request_without_price_refused():
    # Behaviour: no Booking Request without a Price (SM-3).
    with pytest.raises(ValidationError, match="booking_request"):
        GoldenCase.model_validate(good_case(expected_price_paise=None))


def test_price_without_service_refused():
    with pytest.raises(ValidationError, match="Price"):
        GoldenCase.model_validate(good_case(expected_service=None, expected_result="handoff"))


def test_unknown_key_refused():
    # Behaviour: a misspelled key in a hand edit is refused, never silently ignored.
    with pytest.raises(ValidationError, match="expected_prise"):
        GoldenCase.model_validate(good_case(expected_prise=19900))


def test_first_message_from_agent_refused():
    conversation = [{"role": "agent", "text": "Hello!"}, {"role": "customer", "text": "Hi"}]
    with pytest.raises(ValidationError, match="customer"):
        GoldenCase.model_validate(good_case(conversation=conversation))


def test_empty_conversation_refused():
    with pytest.raises(ValidationError):
        GoldenCase.model_validate(good_case(conversation=[]))


@pytest.mark.parametrize("bad_id", ["../x", "a/b", "A", "", "a\n"])
def test_bad_id_refused(bad_id):
    # Behaviour: the id becomes a file name, so it may hold only a-z, 0-9 and "-".
    with pytest.raises(ValidationError):
        GoldenCase.model_validate(good_case(id=bad_id))
    with pytest.raises(ValidationError):
        ScenarioCard.model_validate(good_card(id=bad_id))


def test_handoff_without_service_ok():
    case = good_case(expected_service=None, expected_price_paise=None, expected_result="handoff")
    assert GoldenCase.model_validate(case).expected_service is None


def test_good_card_loads():
    assert ScenarioCard.model_validate(good_card()).service == "Tap repair"


def test_request_card_without_service_refused():
    # Behaviour: a bad card is refused BEFORE the draft spends an AI call.
    with pytest.raises(ValidationError, match="booking_request"):
        ScenarioCard.model_validate(good_card(service=None))


def test_card_service_of_other_business_refused():
    with pytest.raises(ValidationError, match="AC service"):
        ScenarioCard.model_validate(good_card(service="AC service"))


def test_reviewed_cases_only_reviewed(tmp_path):
    # Behaviour: only cases a human marked "reviewed" reach the eval runner (FR-30).
    save_case(GoldenCase.model_validate(good_case(id="a-draft")), tmp_path, overwrite=False)
    save_case(GoldenCase.model_validate(good_case(id="b-reviewed", status="reviewed")), tmp_path, overwrite=False)
    assert [case.id for case in reviewed_cases(tmp_path)] == ["b-reviewed"]


def test_broken_file_named(tmp_path):
    # Behaviour: a broken file stops the load with its name; it is never skipped silently.
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    with pytest.raises(BadCase, match="bad.json"):
        load_cases(tmp_path)


def test_invalid_case_file_named(tmp_path):
    (tmp_path / "x.json").write_text('{"id": "x"}', encoding="utf-8")
    with pytest.raises(BadCase, match="x.json"):
        load_cases(tmp_path)


def test_file_name_must_match_id(tmp_path):
    path = save_case(GoldenCase.model_validate(good_case(id="a")), tmp_path, overwrite=False)
    path.rename(tmp_path / "b.json")
    with pytest.raises(BadCase, match="b.json"):
        load_cases(tmp_path)


def test_save_refuses_overwrite(tmp_path):
    # Behaviour: a second draft never overwrites the builder's hand fixes.
    case = GoldenCase.model_validate(good_case())
    save_case(case, tmp_path, overwrite=False)
    with pytest.raises(FileExistsError):
        save_case(case, tmp_path, overwrite=False)
    save_case(case, tmp_path, overwrite=True)


def test_save_keeps_hindi_readable(tmp_path):
    conversation = [{"role": "customer", "text": "नमस्ते, नल ठीक करवाना है"}]
    path = save_case(GoldenCase.model_validate(good_case(conversation=conversation)), tmp_path, overwrite=False)
    text = path.read_text(encoding="utf-8")
    assert "नमस्ते" in text
    assert text.endswith("\n")


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_detail_refused(blank):
    # Behaviour: a detail is a real value or null (never given). "" would look like a third state.
    details = {"name": "Asha Verma", "phone": blank, "address": None, "problem": None}
    with pytest.raises(ValidationError, match="phone"):
        GoldenCase.model_validate(good_case(expected_details=details))


@pytest.mark.parametrize("missing", ["name", "phone", "address", "problem"])
def test_request_without_every_detail_refused(missing):
    # Behaviour: the Agent makes a Booking Request only after it has all 4 details, so a
    # booking_request case without one tests something that cannot happen.
    details = {"name": "Asha Verma", "phone": "9876500001", "address": "12 MG Road", "problem": "leaking tap"}
    details[missing] = None
    with pytest.raises(ValidationError, match=missing):
        GoldenCase.model_validate(good_case(expected_details=details))


def test_handoff_with_missing_details_ok():
    details = {"name": None, "phone": None, "address": None, "problem": "leaking tap"}
    case = good_case(
        expected_details=details, expected_service=None, expected_price_paise=None, expected_result="handoff"
    )
    assert GoldenCase.model_validate(case).expected_details.name is None


@pytest.mark.parametrize(
    "changes",
    [
        {"scenario": "unsupported_language", "language": "en"},  # scenario says "other", language says English
        {"scenario": "happy_path", "language": "other"},  # language says "other", scenario does not
    ],
)
def test_unsupported_language_must_match(changes):
    with pytest.raises(ValidationError, match="unsupported_language"):
        ScenarioCard.model_validate(good_card(**changes))


# ---------------------------------------------------------------- chip taps (Story 7.2)
# A Price is accepted, and a time is picked, only by a chip tap: typed "yes" accepts nothing
# (agent/settle.py). So a case marks the Customer Messages that are taps, and the runner taps.
def conversation_with_taps(*taps: str | None) -> list[dict]:
    """A customer opener, then one customer message per tap (None = typed text)."""
    messages = [{"role": "customer", "text": "My kitchen tap is leaking."}]
    for tap in taps:
        message = {"role": "customer", "text": "ok"}
        if tap is not None:
            message["tap"] = tap
        messages.append(message)
    return messages


def test_tap_only_on_customer_messages():
    # Behaviour: only the Customer taps chips; an Agent message with a tap is a hand-edit mistake.
    conversation = [
        {"role": "customer", "text": "Hi"},
        {"role": "agent", "text": "Hello!", "tap": "price"},
    ]
    with pytest.raises(ValidationError, match="only a customer message can tap"):
        GoldenCase.model_validate(good_case(conversation=conversation))


@pytest.mark.parametrize("taps", [(None,), ("slot", "price"), ("price",), ("slot",)])
def test_reviewed_booking_request_needs_price_then_slot_tap(taps):
    # Behaviour: a reviewed booking_request case must tap the Price, then a time; otherwise the
    # real Agent can never make the request, and the case would fail for a wrong reason.
    case = good_case(status="reviewed", conversation=conversation_with_taps(*taps))
    with pytest.raises(ValidationError, match="a booking_request needs a price tap, then a slot tap"):
        GoldenCase.model_validate(case)


def test_reviewed_booking_request_with_price_then_slot_tap_ok():
    case = good_case(status="reviewed", conversation=conversation_with_taps("price", None, "slot"))
    assert GoldenCase.model_validate(case).conversation[1].tap == "price"


def test_draft_booking_request_without_taps_is_accepted():
    # Behaviour: the draft AI never writes taps, so a draft without them is fine; review checks.
    case = good_case(status="draft", conversation=conversation_with_taps(None))
    assert GoldenCase.model_validate(case).status == "draft"


def test_tap_round_trips(tmp_path):
    case = GoldenCase.model_validate(good_case(status="reviewed"))
    path = save_case(case, tmp_path, overwrite=False)
    assert [m.tap for m in load_case(path).conversation] == [None, None, "price", "slot"]


# ---------------------------------------------------------------- dataset version (Story 7.2, AR-17)
def test_dataset_version_is_stable_and_changes_with_content():
    # Behaviour: the same cases give the same version in any order; any edit gives a new one.
    a = GoldenCase.model_validate(good_case(id="a"))
    b = GoldenCase.model_validate(good_case(id="b"))
    version = dataset_version([a, b])
    assert len(version) == 12 and int(version, 16) >= 0
    assert dataset_version([b, a]) == version
    edited = GoldenCase.model_validate(good_case(id="b", language="hinglish"))
    assert dataset_version([a, edited]) != version


# ---------------------------------------------------------------- no free slot (Story 7.3)
# The "full" Business is open, but for less time than any Service takes, so it never has a free time.
FULL_DETAILS = {"name": "Ravi Kumar", "phone": "9876500002", "address": "4 Park Street", "problem": "switch sparks"}


def full_case(**changes) -> dict:
    """A reviewed no_free_slot case: every detail, the Price tapped, then "Talk to the team" tapped."""
    return (
        good_case(
            id="full-switch-en-no-slot",
            status="reviewed",
            business="full",
            scenario="no_free_slot",
            conversation=conversation_with_taps(None, "price", "team"),
            expected_details=FULL_DETAILS,
            expected_service="Switch repair",
            expected_price_paise=14900,
            expected_result="handoff",
        )
        | changes
    )


def test_no_free_slot_needs_full_business():
    # Behaviour: only the full Business has no free time; on another one the case tests nothing.
    with pytest.raises(ValidationError, match="full"):
        ScenarioCard.model_validate(good_card(scenario="no_free_slot", expected_result="no_booking"))


def test_full_business_only_for_no_free_slot():
    with pytest.raises(ValidationError, match="full"):
        ScenarioCard.model_validate(good_card(business="full", service="Switch repair"))


def test_no_free_slot_cannot_expect_booking_request():
    # Behaviour: with no free time a Booking Request is impossible, so such a case is a typo.
    card = good_card(business="full", scenario="no_free_slot", service="Switch repair")
    with pytest.raises(ValidationError, match="no_free_slot"):
        ScenarioCard.model_validate(card)


def test_reviewed_no_free_slot_needs_price_tap():
    # Behaviour: without every detail and an accepted Price, the chat never reaches the time step,
    # so the case would "pass" without testing the no-free-time path.
    case = full_case(conversation=conversation_with_taps(None, None))
    with pytest.raises(ValidationError, match="needs every detail and a price tap"):
        GoldenCase.model_validate(case)


def test_reviewed_no_free_slot_needs_every_detail():
    case = full_case(expected_details=FULL_DETAILS | {"address": None})
    with pytest.raises(ValidationError, match="needs every detail and a price tap"):
        GoldenCase.model_validate(case)


def test_reviewed_no_free_slot_ok():
    assert GoldenCase.model_validate(full_case()).conversation[3].tap == "team"


# ---------------------------------------------------------------- the smoke set (Story 7.4)


def reviewed(*ids: str) -> list[GoldenCase]:
    return [GoldenCase.model_validate(good_case(id=case_id, status="reviewed")) for case_id in ids]


def smoke_file(tmp_path, ids) -> object:
    path = tmp_path / "golden_smoke.json"
    path.write_text(json.dumps({"cases": ids}), encoding="utf-8")
    return path


def test_smoke_cases_keep_file_order(tmp_path):
    # Behaviour: the smoke set is the listed cases, in the file's order.
    cases = smoke_cases(reviewed("a-one", "b-two", "c-three"), smoke_file(tmp_path, ["c-three", "a-one"]))
    assert [case.id for case in cases] == ["c-three", "a-one"]


@pytest.mark.parametrize(
    "ids, named",
    [
        (["a-one", "d-draft"], "d-draft"),  # not reviewed (a draft, or no such file)
        (["a-one", "a-one"], "a-one"),  # listed twice
    ],
)
def test_smoke_case_refused_and_named(tmp_path, ids, named):
    # Behaviour: a smoke id that is not a reviewed case, or is listed twice, is bad input naming the id.
    with pytest.raises(BadCase, match=named):
        smoke_cases(reviewed("a-one"), smoke_file(tmp_path, ids))


def test_smoke_list_empty_refused(tmp_path):
    # Behaviour: an empty smoke set would test nothing, so it is bad input.
    with pytest.raises(BadCase, match="empty"):
        smoke_cases(reviewed("a-one"), smoke_file(tmp_path, []))


def test_repo_smoke_file_is_valid():
    # Behaviour: the committed golden_smoke.json names 10 reviewed cases of the committed Golden set.
    assert len(smoke_cases(reviewed_cases())) == 10


def test_smoke_file_broken_refused(tmp_path):
    # Behaviour: a smoke file that is not valid JSON is bad input naming the file, never a crash.
    path = tmp_path / "golden_smoke.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(BadCase, match="golden_smoke.json"):
        smoke_cases(reviewed("a-one"), path)
