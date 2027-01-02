# understand (story 10.1, FR-35, FR-37): the AI turns a question into a checked report request.
# metered_reply is replaced here, so these tests need no Redis: they check what goes to the AI,
# and what our code does with the AI's answer.
import uuid
from datetime import date

import pytest

from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import AIReply, ToolCall
from app.modules.agent.metered import NoAIReply
from app.modules.assistant import understand as understand_module
from app.modules.assistant.request import Period, ReportRequest
from app.modules.assistant.understand import ASK_PROMPT, REPORT_TOOL, PreviousQuestion, Refusal, understand
from app.modules.business.schemas import ServiceOut

BUSINESS_ID = uuid.UUID("0197c1de-0000-7000-8000-0000000000aa")
AC = ServiceOut(
    service_id=uuid.UUID("0197c1de-0000-7000-8000-000000000001"),
    name="AC service {today}",  # odd on purpose: a name must not fill another blank
    duration_minutes=60,
    price_paise=49900,
    is_active=True,
)
OLD = AC.model_copy(update={"service_id": uuid.UUID(int=2), "name": "Old service", "is_active": False})

PREVIOUS = PreviousQuestion(
    question="How many AC jobs {services} last week?",  # odd on purpose, like the name above
    request=ReportRequest(topic="completed_jobs", service_id=AC.service_id, period=Period(kind="last_week")),
)


def _ask(
    monkeypatch, answer: AIReply | Exception, previous: PreviousQuestion | None = None
) -> tuple[ReportRequest | Refusal, dict]:
    """understand's result when the AI gives this answer, and what the AI was sent."""
    sent: dict = {}

    def fake_metered_reply(ai, business_id, prompt_version, system, turns, deadline, **options):
        sent.update(business_id=business_id, version=prompt_version, system=system, turns=turns, **options)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(understand_module, "metered_reply", fake_metered_reply)
    today = date(2026, 12, 2)
    result = understand(FakeAI(), BUSINESS_ID, "How many AC jobs?", [AC, OLD], today, deadline=1.0, previous=previous)
    return result, sent


def _call(name: str, **arguments) -> AIReply:
    return AIReply("", 0, 0, tool_call=ToolCall("1", name, arguments))


def test_tool_call_becomes_a_checked_request(monkeypatch):
    answer = _call("make_report", topic="completed_jobs", service_id=str(AC.service_id), period={"kind": "last_month"})

    request, sent = _ask(monkeypatch, answer)

    assert isinstance(request, ReportRequest)
    assert (request.topic, request.service_id) == ("completed_jobs", AC.service_id)
    assert request.period is not None and request.period.kind == "last_month"
    assert (sent["business_id"], sent["version"]) == (BUSINESS_ID, "ask.v2")
    assert [turn.text for turn in sent["turns"]] == ["How many AC jobs?"]
    assert list(sent["tools"]) == [REPORT_TOOL]


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(AIReply("You finished 7 jobs.", 0, 0), id="text: the AI made up a number"),
        pytest.param(_call("run_sql", topic="completed_jobs"), id="another tool"),
        pytest.param(_call("make_report", topic="completed_jobs", service_id="AC"), id="bad arguments"),
        pytest.param(_call("make_report"), id="no topic"),
        pytest.param(_call("make_report", topic="cannot_answer"), id="cannot answer"),
    ],
)
def test_unusable_answer_cannot_be_answered(monkeypatch, answer):
    assert _ask(monkeypatch, answer)[0] == "cannot_answer"


def test_previous_question_and_request_are_sent(monkeypatch):
    _, sent = _ask(monkeypatch, _call("make_report", topic="cannot_answer"), PREVIOUS)

    assert "How many AC jobs {services} last week?" in sent["system"]
    # Only the fields that were asked for: a null would look like a choice.
    assert (
        f'{{"topic":"completed_jobs","service_id":"{AC.service_id}","period":{{"kind":"last_week"}}}}' in sent["system"]
    )
    assert "{previous}" not in sent["system"]


def test_without_previous_the_prompt_says_none(monkeypatch):
    _, sent = _ask(monkeypatch, _call("make_report", topic="cannot_answer"))
    assert sent["system"].rstrip().endswith("(none)")


@pytest.mark.parametrize("topic", ["cannot_answer", "completed_jobs"])
def test_follow_up_without_previous_needs_the_full_question(monkeypatch, topic):
    # With a topic too: the AI filled in something the Owner never said, so we do not count it.
    assert _ask(monkeypatch, _call("make_report", follow_up=True, topic=topic))[0] == "needs_full_question"


def test_follow_up_with_previous_is_a_full_request(monkeypatch):
    answer = _call("make_report", follow_up=True, topic="completed_jobs", period={"kind": "last_month"})
    assert _ask(monkeypatch, answer, PREVIOUS)[0] == ReportRequest(
        topic="completed_jobs", period=Period(kind="last_month")
    )


def test_follow_up_that_cannot_be_answered(monkeypatch):
    # There is a question before, so "ask the full question" would not help.
    answer = _call("make_report", follow_up=True, topic="cannot_answer")
    assert _ask(monkeypatch, answer, PREVIOUS)[0] == "cannot_answer"


def test_follow_up_flag_is_not_part_of_the_request(monkeypatch):
    answer = _call("make_report", follow_up=False, topic="completed_jobs")
    assert _ask(monkeypatch, answer)[0] == ReportRequest(topic="completed_jobs")
    assert answer.tool_call is not None and "follow_up" in answer.tool_call.arguments  # the reply is not changed


@pytest.mark.parametrize("flag", ["yes", 1, None])
def test_bad_follow_up_flag_cannot_be_answered(monkeypatch, flag):
    answer = _call("make_report", follow_up=flag, topic="completed_jobs")
    assert _ask(monkeypatch, answer)[0] == "cannot_answer"


def test_ai_failure_passes_through(monkeypatch):
    with pytest.raises(NoAIReply):
        _ask(monkeypatch, NoAIReply("ai_failed"))


def test_prompt_lists_services_and_today(monkeypatch):
    _, sent = _ask(monkeypatch, _call("make_report", topic="cannot_answer"))

    assert "Wednesday, 2 December 2026" in sent["system"]
    # Inactive Services too: the Owner can ask about old jobs.
    assert f"- {AC.service_id}: AC service {{today}}" in sent["system"]
    assert f"- {OLD.service_id}: Old service" in sent["system"]
    assert "{services}" not in sent["system"]


def test_tool_offers_every_topic_and_period_the_code_knows():
    # The form the AI sees and the form the code checks are one list, so they cannot drift apart.
    fields = REPORT_TOOL.parameters["properties"]
    assert set(fields) == set(ReportRequest.model_fields) | {"follow_up"}
    assert fields["follow_up"]["type"] == "boolean"
    assert "follow_up" in REPORT_TOOL.parameters["required"]
    assert set(fields["topic"]["enum"]) == {
        "completed_jobs", "bookings_by_status", "new_conversations", "waiting_requests", "cannot_answer"
    }  # fmt: skip
    for kind in fields["period"]["properties"]["kind"]["enum"]:
        assert kind in ASK_PROMPT.template
