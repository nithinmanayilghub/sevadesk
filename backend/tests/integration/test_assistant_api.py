# POST /api/v1/assistant/questions (story 10.1, FR-35 to FR-37): a question in, an exact answer out.
# The AI is a FakeAI with a script (or a recording one), so no test calls a real AI.
# The fixed clock: "now" is Mon 30 Nov 2026 00:00 in India.
import logging
import time
from datetime import timedelta

import pytest
from tests.integration.booking_helpers import HOUR, MON_10, NOW, book, fixed_clock, make_shop
from tests.integration.test_booking_requests import sql
from tests.integration.test_inbox_list import new_chat

from app.core.db import get_engine
from app.core.redis_client import get_redis
from app.core.settings import get_settings
from app.modules.agent import cap, metered
from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import AIFailed, AIReply, ToolCall, get_ai
from app.modules.assistant import service
from app.modules.business import service as business_service

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

URL = "/api/v1/assistant/questions"
NO_AI = "We can't answer questions right now. Please try again later."


def _fake(on_reply=None, delay_seconds=0.0, **request) -> FakeAI:
    """An AI that fills in this report request."""
    script = [ToolCall("1", "make_report", request)]
    return FakeAI(on_reply=on_reply, delay_seconds=delay_seconds, script=script)


@pytest.fixture
def use_ai(monkeypatch):
    def use(ai) -> None:
        monkeypatch.setattr(service, "get_ai", lambda: ai)

    return use


class RecordingAI(FakeAI):
    """Keeps everything that is sent to the AI."""

    def __init__(self, **request):
        super().__init__(script=[ToolCall("1", "make_report", request)])
        self.sent = ""
        self.calls = 0

    def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
        self.calls += 1
        self.sent += f"{system} {turns} {tools} {steps}"
        return super().reply(system, turns, timeout_seconds, tools, steps, may_call_tools)


class TwoStepAI(FakeAI):
    """Like the real AI: it fills in the form when it gets the tool, else it writes this text.
    before_words runs at the start of the second call."""

    def __init__(self, words="You finished 1 job.", before_words=None, **request):
        super().__init__(script=[ToolCall("1", "make_report", request)])
        self.words, self.before_words = words, before_words

    def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
        if tools:
            return super().reply(system, turns, timeout_seconds, tools, steps, may_call_tools)
        if self.before_words is not None:
            self.before_words(timeout_seconds)
        return AIReply(self.words, 1, 1)


def _ask(client, question="How many jobs did we finish today?"):
    return client.post(URL, json={"question": question})


def test_owner_gets_exact_numbers(sign_up_owner, use_ai):
    owner, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "completed")
    use_ai(_fake(topic="completed_jobs", period={"kind": "today"}))

    response = _ask(owner)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "answered": True,
        "language": "en",
        "text": "Finished jobs: 1. Value of finished jobs: ₹499.",
        "words": None,  # this FakeAI writes no words
        "counted": "Finished jobs",
        "parts": [
            {
                "period": "Today (30 Nov 2026, not finished yet)",
                "text": "Finished jobs: 1. Value of finished jobs: ₹499.",
                "lines": [],
            }
        ],
        "note": 'The final amount can differ: each Price is a "starting from" amount.',
    }


def test_owner_sees_words_and_the_numbers(sign_up_owner, use_ai):
    owner, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "completed")
    use_ai(TwoStepAI(topic="completed_jobs", period={"kind": "today"}))

    answer = _ask(owner).json()

    assert answer["words"] == "You finished 1 job."
    assert answer["text"] == answer["parts"][0]["text"] == "Finished jobs: 1. Value of finished jobs: ₹499."


def test_wrong_number_shows_the_plain_result(sign_up_owner, use_ai, caplog):
    owner, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "completed")
    use_ai(TwoStepAI("You finished 2 jobs.", topic="completed_jobs"))

    with caplog.at_level(logging.INFO):
        response = _ask(owner)

    assert response.status_code == 200
    assert response.json()["words"] is None
    assert response.json()["text"].startswith("Finished jobs: 1.")
    [line] = [r for r in caplog.records if r.getMessage() == "assistant question finished"]
    assert (line.outcome, line.words) == ("answered", "refused")


@pytest.mark.parametrize("why", ["ai_failed", "too_slow", "daily_cap"])
def test_second_call_problem_shows_the_plain_result(sign_up_owner, use_ai, monkeypatch, caplog, why):
    # The numbers are ready before the second call, so its failure must never hide them.
    owner, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "completed")
    second_calls = []

    def problem(timeout_seconds):
        second_calls.append(timeout_seconds)
        if why == "too_slow":
            time.sleep(timeout_seconds)
        raise AIFailed("timeout" if why == "too_slow" else "error")

    use_ai(TwoStepAI(before_words=problem, topic="completed_jobs"))
    if why == "too_slow":
        monkeypatch.setattr(service, "WORDS_DEADLINE_SECONDS", 0.5)
        monkeypatch.setattr(metered, "MIN_AI_SECONDS", 0.1)
    if why == "daily_cap":  # exactly one more call is allowed
        get_redis().set(cap.cap_key(business_id, cap.utc_today()), get_settings().agent_daily_cap - 1)

    with caplog.at_level(logging.INFO):
        response = _ask(owner)

    assert response.status_code == 200
    assert response.json()["words"] is None
    assert response.json()["text"].startswith("Finished jobs: 1.")
    assert len(second_calls) == (0 if why == "daily_cap" else 1)
    assert all(seconds <= service.WORDS_DEADLINE_SECONDS for seconds in second_calls)  # its own time limit
    [line] = [r for r in caplog.records if r.getMessage() == "assistant question finished"]
    assert (line.outcome, line.words) == ("answered", "no_ai")


@pytest.mark.parametrize("role", ["staff", "technician"])
def test_staff_and_technician_get_403(sign_up_owner, invite_member, use_ai, role):
    owner, _, _ = make_shop(sign_up_owner)
    member = invite_member(owner, [role])
    ai = RecordingAI(topic="completed_jobs")
    use_ai(ai)

    assert _ask(member.client).status_code == 403
    assert ai.sent == ""  # refused before any AI call


def test_without_login_is_401(client):
    assert _ask(client).status_code == 401


def test_ai_gets_no_saved_personal_data(sign_up_owner, invite_member, use_ai):
    owner, business_id, service_id = make_shop(sign_up_owner)
    owner_email = owner.get("/api/v1/team").json()["members"][0]["email"]
    book(business_id, service_id, MON_10, "completed", address="12 MG Road", problem="Fan makes noise")
    new_chat(business_id, "My secret message")
    sql("UPDATE customers SET name = 'Asha Rao' WHERE business_id = :b", b=business_id)
    # One phone per Customer in a Business, so only the booked Customer gets it.
    sql(
        "UPDATE customers SET phone = '9876543210' "
        "WHERE id = (SELECT customer_id FROM bookings WHERE business_id = :b)",
        b=business_id,
    )
    technician = invite_member(owner, ["technician"])
    ai = RecordingAI(topic="completed_jobs", split_by="technician")
    use_ai(ai)

    answer = _ask(owner, "Who did the most jobs?").json()

    assert ai.calls == 2  # the form, then the words: the second call carries the result
    assert "- [TECH_A]: " in ai.sent  # a token stands in for the email
    assert "Fan repair" in ai.sent and "Who did the most jobs?" in ai.sent  # the recorder works
    for secret in ("Asha", "9876543210", "MG Road", "noise", "secret message", owner_email, technician.email):
        assert secret not in ai.sent
    # The Owner does see the emails: code adds them after the AI call.
    assert {line["label"] for line in answer["parts"][0]["lines"]} == {owner_email, technician.email}


def test_typed_phone_is_hidden_from_ai_logs_and_spans(sign_up_owner, use_ai, caplog, spans):
    owner, _, _ = make_shop(sign_up_owner)
    ai = RecordingAI(topic="cannot_answer")
    use_ai(ai)
    spans.clear()

    with caplog.at_level(logging.INFO):
        response = _ask(owner, "Did 98765, 43210 book the zebra job?")

    assert response.json()["answered"] is False
    assert "******3210" in ai.sent and "98765" not in ai.sent
    logged = " ".join(str(record.__dict__) for record in caplog.records)
    traced = " ".join(str(dict(span.attributes)) + str(span.events) for span in spans.finished())
    assert "assistant question finished" in logged
    for text in (logged, traced):
        assert "98765" not in text
        assert "zebra" not in text  # no question text at all


def test_log_line_says_what_happened_without_the_answer(sign_up_owner, use_ai, caplog):
    owner, _, _ = make_shop(sign_up_owner)
    use_ai(_fake(topic="completed_jobs", split_by="service"))

    with caplog.at_level(logging.INFO):
        _ask(owner)

    [line] = [r for r in caplog.records if r.getMessage() == "assistant question finished"]
    assert (line.outcome, line.topic, line.split_by, line.compared) == ("answered", "completed_jobs", "service", False)


def test_no_database_connection_is_held_during_the_ai_call(sign_up_owner, use_ai):
    owner, _, _ = make_shop(sign_up_owner)
    held = []
    use_ai(_fake(on_reply=lambda: held.append(get_engine().pool.checkedout()), topic="completed_jobs"))

    assert _ask(owner).status_code == 200
    assert held == [0, 0]  # the form, then the words


def test_midnight_during_the_ai_call_keeps_the_day_the_ai_saw(sign_up_owner, use_ai, monkeypatch):
    owner, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "completed")
    late = NOW + timedelta(hours=23, minutes=59)  # Monday 23:59
    monkeypatch.setattr(business_service, "_now", lambda: late)

    def midnight_passes():
        monkeypatch.setattr(business_service, "_now", lambda: late + HOUR)

    use_ai(_fake(on_reply=midnight_passes, topic="completed_jobs", period={"kind": "today"}))

    [part] = _ask(owner).json()["parts"]
    assert part["period"].startswith("Today (30 Nov 2026")
    assert part["text"].startswith("Finished jobs: 1.")


def _break(why: str, business_id, use_ai, monkeypatch) -> None:
    def fail():
        raise AIFailed("error")

    def real_ai_with(**env):
        for name in ("AI_PROVIDER", "AI_MODEL", "OPENAI_API_KEY"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        get_settings.cache_clear()
        get_ai.cache_clear()

    use = {"topic": "completed_jobs"}
    match why:
        case "daily_cap":
            use_ai(_fake(**use))
            get_redis().set(cap.cap_key(business_id, cap.utc_today()), 1_000_000)
        case "monthly_budget":
            use_ai(_fake(**use))
            get_redis().set(cap.budget_key(cap.utc_month()), 10**12)
        case "redis_down":
            use_ai(_fake(**use))
            monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")  # port 1 refuses at once
            get_settings.cache_clear()
            get_redis.cache_clear()
        case "ai_failed":
            use_ai(_fake(on_reply=fail, **use))
        case "too_slow":
            # Under MIN_AI_SECONDS the AI is not called at all, and this must test a call that is cut off.
            use_ai(_fake(delay_seconds=5, **use))
            monkeypatch.setattr(service, "ASK_DEADLINE_SECONDS", 0.5)
            monkeypatch.setattr(metered, "MIN_AI_SECONDS", 0.1)
        case "no_ai_settings":
            real_ai_with()
        case "no_api_key":
            # A blank key, as compose sends it when .env has none.
            real_ai_with(AI_PROVIDER="openai", AI_MODEL="gpt-6-luna", OPENAI_API_KEY="")


@pytest.mark.parametrize(
    "why", ["daily_cap", "monthly_budget", "redis_down", "ai_failed", "too_slow", "no_ai_settings", "no_api_key"]
)
def test_every_ai_problem_gives_the_one_fixed_message(sign_up_owner, use_ai, monkeypatch, why):
    owner, business_id, _ = make_shop(sign_up_owner)
    _break(why, business_id, use_ai, monkeypatch)

    response = _ask(owner)

    assert response.status_code == 503
    assert response.json()["error"]["message"] == NO_AI
    if why != "redis_down":  # the Dashboard counts its polls in Redis (as before this story)
        assert owner.get("/api/v1/dashboard").status_code == 200


def test_slow_ai_is_called_and_then_cut_off(sign_up_owner, use_ai, monkeypatch, caplog):
    # The Owner waits for the time limit, not for the slow AI.
    owner, business_id, _ = make_shop(sign_up_owner)
    _break("too_slow", business_id, use_ai, monkeypatch)
    started = time.monotonic()
    with caplog.at_level(logging.INFO):
        assert _ask(owner).status_code == 503
    assert time.monotonic() - started < 3
    assert "ai_failed" in [getattr(record, "outcome", None) for record in caplog.records]  # not "deadline"


def test_eleventh_question_in_a_minute_is_refused(sign_up_owner, use_ai):
    owner, _, _ = make_shop(sign_up_owner)
    use_ai(_fake(topic="new_conversations"))
    for _ in range(10):
        assert _ask(owner).status_code == 200

    response = _ask(owner)

    assert response.status_code == 429
    assert response.json()["error"]["message"] == "Too many questions. Please try again in a minute."
    assert 0 < int(response.headers["Retry-After"]) <= 60


@pytest.mark.parametrize(
    "ai",
    [
        pytest.param(FakeAI(), id="text"),
        pytest.param(_fake(topic="cannot_answer"), id="unclear"),
        pytest.param(
            _fake(topic="completed_jobs", service_id="0197c1de-0000-7000-8000-000000000001"), id="unknown service"
        ),
    ],
)
def test_unknown_service_and_unclear_question_cannot_be_answered(sign_up_owner, use_ai, ai):
    owner, _, _ = make_shop(sign_up_owner)
    use_ai(ai)

    answer = _ask(owner, "कल मौसम कैसा होगा 42?").json()

    assert (answer["answered"], answer["language"], answer["parts"]) == (False, "hi", [])
    assert not any(char.isdigit() for char in answer["text"])


@pytest.mark.parametrize(
    ("question", "message"),
    [("   ", "Write a question first."), ("x" * 501, "A question can be at most 500 characters.")],
)
def test_blank_and_too_long_question_is_422(sign_up_owner, question, message):
    owner, _ = sign_up_owner()
    response = _ask(owner, question)
    assert response.status_code == 422
    assert response.json()["error"]["fields"] == [{"field": "question", "message": message}]


def test_question_is_trimmed_before_it_is_measured(sign_up_owner, use_ai):
    owner, _, _ = make_shop(sign_up_owner)
    use_ai(_fake(topic="new_conversations"))
    assert _ask(owner, "  " + "x" * 500 + "  ").status_code == 200
