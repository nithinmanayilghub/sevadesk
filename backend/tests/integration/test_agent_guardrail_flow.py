# Story 6.7 through the real reply job (FR-19, FR-20, FR-21, AD-8): the hand_off tool carries a
# reason, a Message in another script hands off with no AI call, and every draft passes the
# post-check (one rewrite, then a guardrail Handoff).
import logging
import typing

from tests.integration.test_agent_reply import RecordingAI, add_service, fallback_reasons, row, turn_lines

from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import AIReply, ToolCall
from app.modules.agent.metered import NoReplyReason
from app.modules.agent.prompts import REWRITE_PROMPT, REWRITE_SCRIPT_PROMPT
from app.modules.inbox.agent_chat import HANDOFF_STARTED_TEXT


def hand_off(reason) -> ToolCall:
    return ToolCall("c1", "hand_off", {"reason": reason})


def test_hand_off_reason_reaches_the_turn_line(chat, caplog):
    # Behaviour: the AI's reason is logged; the Customer gets the Handoff copy; a person takes over.
    chat.send("I want to complain")
    with caplog.at_level(logging.INFO):
        saved = chat.answer(1, RecordingAI(script=[hand_off("out_of_scope")]))
    assert saved is not None and saved.body == HANDOFF_STARTED_TEXT
    assert row(chat.conversation_id).state == "handoff"
    [line] = turn_lines(caplog)
    assert (line.outcome, line.handoff_reason) == ("hand_off", "out_of_scope")


def test_hand_off_with_bad_reason_still_hands_off(chat, caplog):
    # Behaviour: a made-up reason never blocks the hand-off; the log says "unknown".
    chat.send("person please")
    with caplog.at_level(logging.INFO):
        chat.answer(1, RecordingAI(script=[hand_off("bored")]))
    assert row(chat.conversation_id).state == "handoff"
    assert turn_lines(caplog)[0].handoff_reason == "unknown"


def test_other_script_hands_off_with_no_ai_call(chat, caplog):
    # Behaviour (FR-19): Tamil text -> the short English Handoff copy, with no AI call and no cost.
    chat.send("வணக்கம், AC வேலை செய்யவில்லை")
    ai = RecordingAI()
    with caplog.at_level(logging.INFO):
        saved = chat.answer(1, ai)
    assert saved is not None and saved.body == HANDOFF_STARTED_TEXT
    assert ai.may_call_tools == []
    [line] = turn_lines(caplog)
    assert (line.handoff_reason, line.ai_calls) == ("other_language", 0)


def test_hand_off_fallback_line_is_info_not_warning(chat, caplog):
    # Behaviour: a hand-off is not a failure, so its "agent fallback saved" line is INFO.
    chat.send("person please")
    with caplog.at_level(logging.INFO):
        chat.answer(1, RecordingAI(script=[hand_off("asked_for_person")]))
    [fallback] = [r for r in caplog.records if r.getMessage() == "agent fallback saved"]
    assert fallback.levelno == logging.INFO


class DraftsAI(FakeAI):
    """While tools are on and script is left: the next scripted tool call. Otherwise: the next text
    from drafts. Records per call: may_call_tools, systems (the system prompt), steps_seen."""

    def __init__(self, drafts, script=()):
        super().__init__(script=script)
        self.drafts = list(drafts)
        self.may_call_tools: list[bool] = []
        self.systems: list[str] = []
        self.steps_seen: list[list] = []

    def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
        self.may_call_tools.append(may_call_tools)
        self.systems.append(system)
        self.steps_seen.append(list(steps))
        if may_call_tools and len(steps) < len(self.script):
            return AIReply("", 1, 0, tool_call=self.script[len(steps)])
        return AIReply(self.drafts.pop(0), 1, 1)


def test_clean_draft_is_sent_with_one_call(chat, caplog):
    # Behaviour: a draft with no money, time, or date is sent as it is: one AI call, no rewrite.
    chat.send("Hi")
    ai = DraftsAI(["Hello! What is your name?"])
    with caplog.at_level(logging.INFO):
        chat.answer(1, ai)
    assert chat.agent_bodies() == ["Hello! What is your name?"]
    [line] = turn_lines(caplog)
    assert (line.ai_calls, line.post_check) == (1, None)


def test_bad_draft_is_rewritten_once(chat, caplog):
    # Behaviour (AD-8): a draft with an amount is written once more, tools off, with the rewrite note.
    chat.send("How much?")
    ai = DraftsAI(["It is five hundred rupees.", "The price shows under this message."])
    with caplog.at_level(logging.INFO):
        chat.answer(1, ai)
    assert chat.agent_bodies() == ["The price shows under this message."]
    assert ai.may_call_tools == [True, False]
    assert REWRITE_PROMPT.template in ai.systems[1]
    [line] = turn_lines(caplog)
    assert (line.post_check, line.ai_calls, line.outcome) == ("money", 2, "replied")


def test_two_bad_drafts_hand_off_with_guardrail(chat, caplog):
    # Behaviour (FR-20): the rewrite fails too -> the Handoff copy, a person takes over (guardrail).
    chat.send("When?")
    ai = DraftsAI(["Tomorrow.", "Kal aayenge."])
    with caplog.at_level(logging.INFO):
        saved = chat.answer(1, ai)
    assert saved is not None and saved.body == HANDOFF_STARTED_TEXT
    assert row(chat.conversation_id).state == "handoff"
    assert fallback_reasons(caplog) == ["guardrail"]
    assert chat.agent_bodies() == []  # the bad drafts are never saved


def test_rewrite_after_a_save_does_not_run_the_tool_again(chat):
    # Behaviour: act, speak, rewrite = 3 calls; the rewrite sees the save's ONE real result.
    chat.send("I am Asha")
    ai = DraftsAI(
        ["Saved, Asha. Your visit is tomorrow.", "Thanks, Asha. What is your phone number?"],
        script=[ToolCall("c1", "save_booking_details", {"name": "Asha"})],
    )
    chat.answer(1, ai)
    assert ai.may_call_tools == [True, False, False]
    assert len(ai.steps_seen[2]) == 1
    assert chat.agent_bodies() == ["Thanks, Asha. What is your phone number?"]


def test_rewrite_that_asks_for_a_tool_falls_back(chat, caplog):
    # Behaviour: the rewrite has tools off; a tool call there is an AI failure (FR-22 copy).
    class ToolOnRewrite(DraftsAI):
        def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
            if len(self.may_call_tools) == 1:  # the second call: the rewrite
                self.may_call_tools.append(may_call_tools)
                return AIReply("", 1, 0, tool_call=hand_off("out_of_scope"))
            return super().reply(system, turns, timeout_seconds, tools, steps, may_call_tools)

    chat.send("Price?")
    with caplog.at_level(logging.INFO):
        chat.answer(1, ToolOnRewrite(["It is 499."]))
    assert fallback_reasons(caplog) == ["ai_failed"]


def test_guardrail_is_a_no_reply_reason():
    assert "guardrail" in typing.get_args(NoReplyReason)


def test_fake_reply_hides_digits(chat):
    # Behaviour: FakeAI plays a model that obeys the Facts rule: it never writes a digit.
    chat.send("My phone is 98765 43210")
    chat.answer(1, FakeAI())
    assert chat.agent_bodies() == ["Fake reply: My phone is ##### #####"]


def test_a_service_name_with_digits_is_sent(chat, caplog):
    # Regression (Story 6.7 review): the Business's own Service name may hold digits: no rewrite.
    add_service(chat.business_id, "2BHK deep clean")
    chat.send("Hi")
    ai = DraftsAI(["Do you need the 2BHK deep clean?"])
    with caplog.at_level(logging.INFO):
        chat.answer(1, ai)
    assert chat.agent_bodies() == ["Do you need the 2BHK deep clean?"]
    assert turn_lines(caplog)[0].ai_calls == 1


def test_devanagari_draft_for_a_hinglish_customer_is_rewritten(chat, caplog):
    # Regression (CI eval on PR #132): a Hinglish Customer got a Devanagari reply. Code catches it
    # and the one rewrite gets the script note, not the facts note.
    chat.send("AC service karwani hai, AC thanda nahi kar raha.")
    ai = DraftsAI(["कृपया अपना नाम बताइए।", "Kripya apna naam bataiye."])
    with caplog.at_level(logging.INFO):
        chat.answer(1, ai)
    assert chat.agent_bodies() == ["Kripya apna naam bataiye."]
    assert REWRITE_SCRIPT_PROMPT.template in ai.systems[1]
    assert REWRITE_PROMPT.template not in ai.systems[1]
    [line] = turn_lines(caplog)
    assert (line.post_check, line.ai_calls) == ("script", 2)


def test_devanagari_draft_for_a_hindi_customer_is_sent(chat, caplog):
    # A Customer who wrote Devanagari once may get Devanagari, even after a Latin chip tap.
    chat.send("नमस्ते, मुझे एसी की सर्विस करवानी है।")
    chat.answer(1, DraftsAI(["कृपया अपना नाम बताइए।"]))
    chat.send("No")
    ai = DraftsAI(["ठीक है, कृपया बताइए कि आप क्या चाहते हैं।"])
    with caplog.at_level(logging.INFO):
        chat.answer(3, ai)
    assert ai.may_call_tools == [True]
    assert turn_lines(caplog)[-1].post_check is None
