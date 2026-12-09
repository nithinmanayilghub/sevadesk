# Story 6.7 through the real reply job (FR-19, FR-20, FR-21, AD-8): the hand_off tool carries a
# reason, a Message in another script hands off with no AI call, and every draft passes the
# post-check (one rewrite, then a guardrail Handoff).
import logging

from tests.integration.test_agent_reply import RecordingAI, row, turn_lines

from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import ToolCall
from app.modules.inbox.service import HANDOFF_STARTED_TEXT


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


def test_fake_reply_hides_digits(chat):
    # Behaviour: FakeAI plays a model that obeys the Facts rule: it never writes a digit.
    chat.send("My phone is 98765 43210")
    chat.answer(1, FakeAI())
    assert chat.agent_bodies() == ["Fake reply: My phone is ##### #####"]
