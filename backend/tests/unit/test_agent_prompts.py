# Unit tests for the versioned reply prompt (stories 6.1, 6.4, 6.11, AR-17, FR-16, FR-19).
from app.modules.agent.prompts import REPLY_PROMPT

BLANKS = {
    "business_name": "Test Shop",
    "step": "collect",
    "missing_details": "phone",
    "services": "- s1: Fan repair",
    "open_days": "Mon: open",
}


def test_reply_prompt_is_v4():
    # Behaviour: a changed prompt is a new file, so each trace names the prompt that made it (AR-17).
    assert REPLY_PROMPT.version == "reply.v4"


def test_render_fills_every_blank():
    text = REPLY_PROMPT.render(**BLANKS)
    for key, value in BLANKS.items():
        assert "{" + key + "}" not in text
        assert value in text
    assert "Current step: collect" in text
    assert "Still missing: phone" in text


def test_render_keeps_braces_in_values():
    # str.replace, not str.format: a Business name with "{" in it cannot break the prompt.
    assert "Shop {x}" in REPLY_PROMPT.render(**BLANKS | {"business_name": "Shop {x}"})


def test_reply_prompt_states_language_rule():
    # FR-19: the reply uses the language AND the script of the Customer's Message.
    assert "Devanagari" in REPLY_PROMPT.template
    assert "Roman" in REPLY_PROMPT.template


def test_prompt_names_only_the_two_tools():
    # Facts come from code now (story 6.11); the AI's only tools are these two.
    for name in ("save_booking_details", "hand_off"):
        assert name in REPLY_PROMPT.template
    for gone in ("list_services", "get_working_hours", "show_service_choices"):
        assert gone not in REPLY_PROMPT.template


def test_price_step_never_lets_the_ai_write_the_price():
    # Behaviour (Story 6.5, AR-13): code shows the Price on a chip; the AI must never write any amount, and
    # must not promise a discount. At slot, it only thanks and says the team confirms the time.
    assert "Never write the Price or any amount yourself." in REPLY_PROMPT.template
    assert "do not promise a discount" in REPLY_PROMPT.template
    assert "At step slot:" in REPLY_PROMPT.template
