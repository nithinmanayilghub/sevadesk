# Tests for evals/write_golden_case.py: the draft-and-review command (Story 7.1, FR-30).
# A stub AI stands in for the real one: same port (AIModel.reply), no network, no cost.
import json

import pytest

from app.modules.agent.ai import AIFailed, AIReply
from evals.engine.golden_cases import GOLDEN_DIR, load_case
from evals.write_golden_case import CARDS_FILE, draft_prompt, load_cards, main

CARD = {
    "id": "tap-en-happy",
    "business": "team",
    "scenario": "happy_path",
    "service": "Tap repair",
    "language": "en",
    "behavior": "Gives every detail when asked.",
    "expected_result": "booking_request",
}
AI_ANSWER = {
    "conversation": [
        {"role": "customer", "text": "My tap is leaking."},
        {"role": "agent", "text": "Sorry to hear that! What is your name?"},
    ],
    "expected_details": {
        "name": "Asha Verma",
        "phone": "9876500001",
        "address": "12 MG Road",
        "problem": "leaking tap",
    },
}
GOOD_ANSWER = json.dumps(AI_ANSWER)


class StubAI:
    """Answers every call with `text`; text=None means the AI fails."""

    model_id = "stub"
    max_output_tokens = 0

    def __init__(self, text: str | None):
        self.text = text
        self.calls: list[dict] = []

    def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
        self.calls.append({"system": system, "may_call_tools": may_call_tools})
        if self.text is None:
            raise AIFailed("timeout")
        return AIReply(self.text, 0, 0)


def setup(tmp_path, text=GOOD_ANSWER):
    cards = tmp_path / "cards.json"
    cards.write_text(json.dumps({"cards": [CARD]}), encoding="utf-8")
    out = tmp_path / "golden"
    return cards, out, StubAI(text)


def draft(cards, out, ai, card_id="tap-en-happy"):
    return main(["draft", card_id, "--cards", str(cards), "--out-dir", str(out)], ai=ai)


def test_draft_writes_draft_case(tmp_path):
    cards, out, ai = setup(tmp_path)
    assert draft(cards, out, ai) == 0
    case = load_case(out / "tap-en-happy.json")
    assert case.status == "draft"
    assert case.expected_service == "Tap repair"
    assert case.expected_price_paise == 19900
    assert ai.calls[0]["may_call_tools"] is False


def test_draft_price_comes_from_seed_not_ai(tmp_path):
    # Behaviour: the AI's own "Price" is thrown away; code takes the Price from the seed data.
    cards, out, ai = setup(tmp_path, json.dumps({**AI_ANSWER, "expected_price_paise": 1}))
    assert draft(cards, out, ai) == 0
    assert load_case(out / "tap-en-happy.json").expected_price_paise == 19900


def test_draft_prompt_has_facts(tmp_path):
    cards, out, ai = setup(tmp_path)
    draft(cards, out, ai)
    system = ai.calls[0]["system"]
    assert "Tap repair: ₹199" in system
    assert "HomeFix Services" in system
    assert CARD["behavior"] in system


def test_draft_strips_code_fences(tmp_path):
    cards, out, ai = setup(tmp_path, "```json\n" + json.dumps(AI_ANSWER) + "\n```")
    assert draft(cards, out, ai) == 0


def test_draft_bad_json_writes_nothing(tmp_path, capsys):
    cards, out, ai = setup(tmp_path, "Sure! Here it is")
    assert draft(cards, out, ai) == 2
    assert "JSON" in capsys.readouterr().out
    assert not list(out.glob("*.json"))


def test_draft_bad_shape_writes_nothing(tmp_path):
    # The AI used a role name we do not accept ("assistant").
    answer = {**AI_ANSWER, "conversation": [{"role": "assistant", "text": "Hi"}]}
    cards, out, ai = setup(tmp_path, json.dumps(answer))
    assert draft(cards, out, ai) == 2
    assert not list(out.glob("*.json"))


def test_draft_ai_failure_writes_nothing(tmp_path, capsys):
    cards, out, ai = setup(tmp_path, None)
    assert draft(cards, out, ai) == 2
    assert "the AI failed: timeout" in capsys.readouterr().out
    assert not list(out.glob("*.json"))


def test_draft_never_overwrites(tmp_path):
    # Behaviour: a second draft refuses BEFORE it calls the AI, and the hand fix stays.
    cards, out, ai = setup(tmp_path)
    draft(cards, out, ai)
    path = out / "tap-en-happy.json"
    fixed = path.read_text(encoding="utf-8").replace("Asha Verma", "Asha V.")
    path.write_text(fixed, encoding="utf-8")
    assert draft(cards, out, ai) == 2
    assert len(ai.calls) == 1
    assert path.read_text(encoding="utf-8") == fixed


def test_unknown_card(tmp_path):
    cards, out, ai = setup(tmp_path)
    assert draft(cards, out, ai, card_id="no-such-card") == 2
    assert ai.calls == []


def add_taps(path) -> None:
    """The builder's hand fix (Story 7.2): add the Price tap and the time tap."""
    case = json.loads(path.read_text(encoding="utf-8"))
    case["conversation"] += [
        {"role": "customer", "text": "Accept", "tap": "price"},
        {"role": "customer", "text": "Tomorrow 10:00 am", "tap": "slot"},
    ]
    path.write_text(json.dumps(case), encoding="utf-8")


def test_review_marks_reviewed(tmp_path):
    cards, out, ai = setup(tmp_path)
    draft(cards, out, ai)
    add_taps(out / "tap-en-happy.json")
    assert main(["review", "tap-en-happy", "--dir", str(out)]) == 0
    assert load_case(out / "tap-en-happy.json").status == "reviewed"


def test_review_refuses_booking_request_without_taps(tmp_path, capsys):
    # Behaviour: review checks the reviewed-only rules too, and leaves the file as it was.
    cards, out, ai = setup(tmp_path)
    draft(cards, out, ai)
    path = out / "tap-en-happy.json"
    before = path.read_text(encoding="utf-8")
    assert main(["review", "tap-en-happy", "--dir", str(out)]) == 2
    assert "price tap" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == before


def test_review_refuses_bad_case_and_keeps_file(tmp_path, capsys):
    # Behaviour: a hand edit that breaks a rule is refused, and the file is not touched.
    cards, out, ai = setup(tmp_path)
    draft(cards, out, ai)
    path = out / "tap-en-happy.json"
    broken = path.read_text(encoding="utf-8").replace("19900", "20000")
    path.write_text(broken, encoding="utf-8")
    assert main(["review", "tap-en-happy", "--dir", str(out)]) == 2
    assert "19900" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == broken


def test_review_missing_case(tmp_path):
    assert main(["review", "nothing-here", "--dir", str(tmp_path)]) == 2


def test_duplicate_card_ids_refused(tmp_path):
    cards = tmp_path / "cards.json"
    cards.write_text(json.dumps({"cards": [CARD, CARD]}), encoding="utf-8")
    assert main(["draft", "tap-en-happy", "--cards", str(cards), "--out-dir", str(tmp_path)], ai=StubAI("{}")) == 2


def test_repo_cards_load():
    # Behaviour: the repo holds the 30 cards of Story 7.3, and each card has its Golden case file.
    cards = load_cards(CARDS_FILE)
    assert len(cards) == 30
    assert {path.stem for path in GOLDEN_DIR.glob("*.json")} == set(cards)


def test_repo_prompt_renders():
    # Behaviour: the real prompt file fills without errors and leaves no $placeholder behind.
    for card in load_cards(CARDS_FILE).values():
        prompt = draft_prompt(card)
        assert "$" not in prompt
        assert any(name in prompt for name in ("CoolBreeze AC Care", "HomeFix Services", "BrightSpark Electricals"))


def test_review_refuses_bad_id_before_any_path(tmp_path, capsys):
    # Behaviour: a bad id is refused BEFORE it becomes a path. A valid case OUTSIDE golden/
    # (here: tmp_path/x.json) must never be read, copied in, or marked reviewed.
    cards, out, ai = setup(tmp_path)
    draft(cards, out, ai)
    (out / "tap-en-happy.json").rename(tmp_path / "tap-en-happy.json")
    assert main(["review", "../tap-en-happy", "--dir", str(out)]) == 2
    assert "id" in capsys.readouterr().out
    assert not (out / "tap-en-happy.json").exists()


@pytest.mark.parametrize("bad_id", ["a/b", "A", ""])
def test_review_refuses_other_bad_ids(tmp_path, bad_id):
    assert main(["review", bad_id, "--dir", str(tmp_path)]) == 2
