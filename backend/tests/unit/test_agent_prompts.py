# Unit tests for the versioned reply prompt (stories 6.1 and 6.4, AR-17, FR-16, FR-19).
from app.modules.agent.prompts import REPLY_PROMPT


def test_reply_prompt_has_version_and_business_name():
    assert REPLY_PROMPT.version == "reply.v2"
    text = REPLY_PROMPT.render("Test Shop")
    assert "Test Shop" in text
    assert "{business_name}" not in text


def test_reply_prompt_states_language_rule():
    # FR-19: the reply uses the language AND the script of the Customer's Message.
    assert "Devanagari" in REPLY_PROMPT.template
    assert "Roman" in REPLY_PROMPT.template


def test_prompt_lists_missing_details():
    # Behaviour: the prompt tells the AI which details it must still ask for (FR-16).
    assert "Still missing: phone" in REPLY_PROMPT.render("Test Shop", ["phone"])
    assert "Still missing: name, address" in REPLY_PROMPT.render("Test Shop", ["name", "address"])
    assert "Still missing: none" in REPLY_PROMPT.render("Test Shop")
    assert "{missing_details}" not in REPLY_PROMPT.render("Test Shop")


def test_reply_prompt_names_every_tool():
    # Each tool the Agent has must be explained to the AI, or it will never use it well.
    from app.modules.agent.tools import TOOLS

    for tool in TOOLS:
        assert tool.name in REPLY_PROMPT.template
