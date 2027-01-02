# Unit tests for the versioned reply prompt (stories 6.1, 6.4, 6.11, AR-17, FR-16, FR-19).
from app.modules.agent.prompts import REPLY_PROMPT, REWRITE_PROMPT
from app.modules.agent.tools import HANDOFF_REASONS, TOOLS

BLANKS = {
    "business_name": "Test Shop",
    "step": "collect",
    "missing_details": "phone",
    "services": "- s1: Fan repair",
    "open_days": "Mon: open",
    "free_times": "shown as buttons",
    "new_booking": "allowed",
    "booking": "confirmed by the team",
}


def test_reply_prompt_is_v11():
    # Behaviour: a changed prompt is a new file, so each trace names the prompt that made it (AR-17).
    assert REPLY_PROMPT.version == "reply.v11"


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


def test_prompt_names_only_its_tools():
    # Facts come from code now (story 6.11); the AI's only tools are these three (#125).
    for name in ("save_booking_details", "start_new_booking", "hand_off"):
        assert name in REPLY_PROMPT.template
    for gone in ("list_services", "get_working_hours", "show_service_choices"):
        assert gone not in REPLY_PROMPT.template


def test_price_step_never_lets_the_ai_write_the_price():
    # Behaviour (Story 6.5, AR-13): code shows the Price on a chip; the AI must never write any amount, and
    # must not promise a discount.
    assert "Never write the Price or any amount yourself." in REPLY_PROMPT.template
    assert "do not promise a discount" in REPLY_PROMPT.template
    assert "At step slot:" in REPLY_PROMPT.template


def test_slot_and_sent_steps_never_let_the_ai_write_a_time():
    # Behaviour (Story 6.6, AR-13): code shows the times as buttons; the AI never writes a time or a date.
    assert "Free times: {free_times}" in REPLY_PROMPT.template
    assert "At step sent:" in REPLY_PROMPT.template
    assert "Never write a time or a date yourself." in REPLY_PROMPT.template
    assert "Never write a visit time or date. The times are buttons made by the system." in REPLY_PROMPT.template
    assert "Never offer a visit time." not in REPLY_PROMPT.template


def test_rewrite_prompt_is_v1():
    # Behaviour (Story 6.7): the rewrite note is its own versioned file, so Langfuse shows a rewrite.
    assert REWRITE_PROMPT.version == "rewrite.v1"
    assert "no digits" in REWRITE_PROMPT.template


def test_prompt_names_every_handoff_reason():
    # Behaviour (Story 6.7, FR-21): the prompt says when to use each hand_off reason.
    for reason in HANDOFF_REASONS:
        assert reason in REPLY_PROMPT.template


def test_price_question_and_goodbye_are_not_a_handoff():
    # Regression: "out_of_scope" was so wide that the AI gave a discount question and
    # "I will message later" to a person. The prompt and the tool must both say that these are not one.
    # (A button tap is code's job: see context.only_tapped.)
    text = REPLY_PROMPT.template
    rule = text[text.index("Do not call hand_off for these.") :]
    assert "asks for a discount" in rule
    assert "Call hand_off only after they say yes to that offer." in rule
    assert "write again later" in rule
    assert "Then call it with reason asked_for_person." in rule  # the yes: never price_question, which code refuses
    assert "No offer is needed" not in text
    [hand_off] = [tool for tool in TOOLS if tool.name == "hand_off"]
    reason = hand_off.parameters["properties"]["reason"]["description"]
    assert "never a price question or a goodbye" in reason


def test_price_question_is_answered_in_the_chat():
    # Regression (error discovery, 2027-01-02): "what does it cost?" got "the team will tell you", but
    # the Price shows in this chat once the details are saved. The Facts rule taught the AI that.
    text = REPLY_PROMPT.template
    facts = text[text.index("Facts:") : text.index("What you know about this Business:")]
    assert "If the Customer asks for a date, a time, or a promise, say that the team will confirm it soon." in facts
    assert "Never say that the team will tell or confirm the Price" in facts
    collect = text[text.index("At step collect:") : text.index("At step price:")]
    assert "the Price shows in this chat after the missing details are saved" in collect
    assert "Do not offer the team for this." in collect


def test_asking_what_a_service_costs_names_the_service():
    # Regression (error discovery, 2027-01-02): "how much does an AC gas refill cost?" names the Service.
    # The AI did not save it and asked "AC service or AC gas refill?", so the Price never came.
    assert "Asking what a Service costs also names it." in REPLY_PROMPT.template


def test_price_step_does_not_tell_the_customer_to_wait():
    # Regression (error discovery, 2027-01-02): the Accept button was on screen, but the reply said
    # "the team will give you more information soon". A discount is still a question for the team.
    text = REPLY_PROMPT.template
    price = text[text.index("At step price:") : text.index("At step slot:")]
    assert "Do not say that the team will contact them or send more information" in price
    assert "asks for a lower price" in price and "offer to connect them to the team" in price


def test_price_answer_has_no_words_the_ai_can_copy_wrong():
    # Regression (eval run, 2027-01-02): the rule said "it is under your reply", and the AI told Customers
    # "the Price shown under my reply", in Hinglish even "under YOUR reply". Give it words it can copy.
    assert "say that it is under your reply" not in REPLY_PROMPT.template
    assert "say that the Price is shown below" in REPLY_PROMPT.template


def test_discount_rule_comes_first_in_the_no_handoff_list():
    # Regression (eval run, 2027-01-02): a cost rule placed before it, and softer words, made the AI hand
    # a discount question to a person at once. It must offer first.
    text = REPLY_PROMPT.template
    rule = text[text.index("Do not call hand_off for these.") :]
    assert rule.index("asks for a discount") < rule.index("asks what a Service costs")
    assert "Say the team can answer price questions" in text


def test_unknown_questions_offer_a_handoff():
    # Behaviour (FR-20): a question the facts cannot answer gets "the team will answer" and an offer.
    assert "Say that the team will answer it" in REPLY_PROMPT.template
    assert "Never write a digit, an amount, a time, or a date" in REPLY_PROMPT.template


def test_prompts_hold_no_digit():
    # Regression (Story 6.7 review): a prompt that shows "7 days" teaches the model a digit the post-check rejects.
    for template in (REPLY_PROMPT.template, REWRITE_PROMPT.template):
        assert not any(char.isdigit() for char in template)


def test_another_job_rule_holds_at_every_step():
    # Behaviour (issue #125): a new job starts a new booking, never a handoff. The rule sits outside
    # the step sections, so it holds at price and slot too (a declined Request), not only at sent.
    text = REPLY_PROMPT.template
    assert "New booking: {new_booking}" in text
    rule = text[text.index("Another job:") :]
    assert "call start_new_booking" in rule and "Do not hand off for a new job." in rule
    assert text.index("Another job:") > text.index("At step sent:")


def test_named_service_is_saved_in_the_same_save():
    # Regression (issue #114): the Customer named the Service ("gas refill karwana hai"), but the AI
    # saved only the other details and asked "AC service or AC gas refill?" again. The rule must tell
    # it to save a named Service at once, and still not guess when the words fit more than one.
    text = REPLY_PROMPT.template
    assert "send its service_id in that same save" in text
    assert "do not guess: leave service_id out" in text
    # The rule comes BEFORE "ask which Service": the AI reads that it may skip the question.
    assert text.index("send its service_id in that same save") < text.index("ask which Service they need. The Customer")


def test_sent_step_follows_the_job():
    # Behaviour (Story 9.3): "the team will confirm it soon" is right only while the request waits.
    # Code says how far the job is (the Booking line). The AI never says when someone arrives.
    text = REPLY_PROMPT.template
    rule = text[text.index("At step sent:") : text.index("Never write a visit time or date.")]
    assert "Booking: {booking}" in text
    assert "Go by the Booking line above" in rule
    assert "If the Booking is waiting" in rule
    assert "Never say when the technician will arrive" in rule
