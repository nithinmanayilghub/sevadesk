# in_words (story 10.2, FR-36, FR-37): the second AI call words the result that our code calculated.
# metered_reply is replaced here, so these tests need no Redis: they check what goes to the AI,
# and that only a checked text comes back.
import re
import uuid
from datetime import date

import pytest

from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import AIReply, ToolCall
from app.modules.agent.metered import NoAIReply
from app.modules.assistant import in_words as in_words_module
from app.modules.assistant.in_words import in_words
from app.modules.assistant.report import Line, PeriodResult, Report
from app.modules.assistant.request import DateRange, Period, ReportRequest

BUSINESS_ID = uuid.UUID("0197c1de-0000-7000-8000-0000000000aa")
NOVEMBER = DateRange(date(2026, 11, 1), date(2026, 11, 30))
RAVI = "ravi99@example.com"  # digits on purpose: they are not a number of the result
PLAIN = PeriodResult(Period(kind="last_month"), NOVEMBER, True, 3, 149900, None, ())


def _by_technician(*lines: Line) -> Report:
    count = sum(line.count for line in lines)
    result = PeriodResult(Period(kind="last_month"), NOVEMBER, True, count, 149900, None, lines)
    return Report(ReportRequest(topic="completed_jobs", split_by="technician"), None, (result,), None, None)


REPORT = Report(ReportRequest(topic="completed_jobs"), None, (PLAIN,), None, None)
TECHNICIANS = _by_technician(Line(RAVI, 2, 99900, None), Line(None, 1, 50000, None))


def _words(monkeypatch, answer: str | AIReply | Exception, report: Report = REPORT, language="en"):
    """in_words' result when the AI gives this answer, and what the AI was sent."""
    sent: dict = {}

    def fake_metered_reply(ai, business_id, prompt_version, system, turns, deadline, **options):
        sent.update(business_id=business_id, version=prompt_version, system=system, turns=turns, options=options)
        if isinstance(answer, Exception):
            raise answer
        return AIReply(answer, 0, 0) if isinstance(answer, str) else answer

    monkeypatch.setattr(in_words_module, "metered_reply", fake_metered_reply)
    return in_words(FakeAI(), BUSINESS_ID, "How many jobs?", report, language, deadline=1.0), sent


def test_checked_text_is_returned(monkeypatch):
    result, sent = _words(monkeypatch, " You finished 3 jobs.\n")
    assert result == ("You finished 3 jobs.", "ok")
    assert (sent["business_id"], sent["version"]) == (BUSINESS_ID, "words.v1")


def test_ai_gets_the_result_and_the_question_only(monkeypatch):
    _, sent = _words(monkeypatch, "You finished 3 jobs.", TECHNICIANS)
    assert "Finished jobs: 3" in sent["system"]
    assert "[TECH_A]: 2" in sent["system"] and "No Technician: 1" in sent["system"]
    assert "@" not in sent["system"]
    assert "{" not in sent["system"]  # every blank is filled in
    assert [turn.text for turn in sent["turns"]] == ["How many jobs?"]
    assert not sent["options"].get("tools")


def test_ai_gets_both_periods_and_the_difference(monkeypatch):
    # Ravi is second in one period and first in the other: still one person, so one token.
    this, last = Period(kind="this_month"), Period(kind="last_month")
    first = PeriodResult(
        this, NOVEMBER, False, 5, 500, None, (Line("asha@x.in", 3, 300, None), Line(RAVI, 2, 200, None))
    )  # fmt: skip
    second = PeriodResult(last, NOVEMBER, True, 7, 700, None, (Line(RAVI, 7, 700, None),))
    request = ReportRequest(
        topic="completed_jobs", split_by="technician", period=this, compare_to=last
    )  # fmt: skip
    (words, outcome), sent = _words(
        monkeypatch, "[TECH_B] did 7 jobs last month.", Report(request, None, (first, second), -2, -200)
    )
    assert "This month" in sent["system"] and "Last month" in sent["system"]
    assert "Difference: -2" in sent["system"]
    assert "[TECH_B]: 2" in sent["system"] and "[TECH_B]: 7" in sent["system"]
    assert (words, outcome) == (f"{RAVI} did 7 jobs last month.", "ok")


def test_tokens_become_emails_after_the_check(monkeypatch):
    result, _ = _words(monkeypatch, "[TECH_A] did 2 jobs.", TECHNICIANS)
    assert result == ("ravi99@example.com did 2 jobs.", "ok")


def test_an_email_that_looks_like_a_token_is_fine(monkeypatch):
    report = _by_technician(Line("tech_ravi@example.com", 2, 99900, None))
    assert _words(monkeypatch, "[TECH_A] did 2 jobs.", report)[0] == ("tech_ravi@example.com did 2 jobs.", "ok")


def test_no_technician_label_does_not_count_as_zero(monkeypatch):
    # "no" alone says 0, and 0 is not in this result. As a label it is fine.
    result, _ = _words(monkeypatch, "No Technician: 1 job.", TECHNICIANS)
    assert result == ("No Technician: 1 job.", "ok")


@pytest.mark.parametrize(
    "text", ["[TECH_Z] did 2 jobs.", "TECH_A did 2 jobs.", "[tech_a] did 2 jobs.", "[Ravi] did 2."]
)
def test_unknown_or_broken_token_is_refused(monkeypatch, text):
    assert _words(monkeypatch, text, TECHNICIANS)[0] == (None, "refused")


def test_wrong_number_is_refused(monkeypatch):
    assert _words(monkeypatch, "You finished 4 jobs.")[0] == (None, "refused")


def test_wrong_language_is_refused(monkeypatch):
    result, sent = _words(monkeypatch, "You finished 3 jobs.", language="hi")
    assert result == (None, "refused")
    assert "Hindi" in sent["system"] and "पूरे हुए काम: 3" in sent["system"]


@pytest.mark.parametrize("reason", ["ai_failed", "daily_cap"])
def test_ai_failure_gives_no_words(monkeypatch, reason):
    assert _words(monkeypatch, NoAIReply(reason))[0] == (None, "no_ai")


def test_a_tool_call_is_not_words(monkeypatch):
    answer = AIReply("You finished 3 jobs.", 0, 0, tool_call=ToolCall("1", "make_report", {}))
    assert _words(monkeypatch, answer)[0] == (None, "refused")


def test_only_twenty_lines_are_sent(monkeypatch):
    report = _by_technician(*(Line(f"t{i}@x.in", 100 - i, 100, None) for i in range(25)))
    result, sent = _words(monkeypatch, "One did 80 jobs.", report)
    assert len(re.findall(r"^- \[TECH_[A-Z]+\]: ", sent["system"], re.MULTILINE)) == 20
    assert "only the 20 biggest" in sent["system"]  # so the AI does not call line 20 "the lowest"
    assert result == (None, "refused")  # line 21 has 80 jobs, but the AI never saw it
