# Unit tests for the versioned reply prompt (story 6.1, AR-17, FR-19).
from app.modules.agent.prompts import REPLY_PROMPT


def test_reply_prompt_has_version_and_business_name():
    assert REPLY_PROMPT.version == "reply.v1"
    text = REPLY_PROMPT.render("Test Shop")
    assert "Test Shop" in text
    assert "{business_name}" not in text


def test_reply_prompt_states_language_rule():
    # FR-19: the reply uses the language AND the script of the Customer's Message.
    assert "Devanagari" in REPLY_PROMPT.template
    assert "Roman" in REPLY_PROMPT.template
