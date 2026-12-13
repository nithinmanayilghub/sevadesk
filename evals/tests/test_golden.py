# Tests for evals/golden.py: the Golden case format (Story 7.1, FR-30).
import pytest
from pydantic import ValidationError

from evals.golden import BadCase, GoldenCase, ScenarioCard, load_cases, reviewed_cases, save_case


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
