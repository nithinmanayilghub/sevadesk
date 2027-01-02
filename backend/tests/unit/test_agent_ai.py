# Unit tests for the AI port (story 6.1, AD-11): the Fake, Claude, Groq and OpenAI adapters, and how
# the provider is chosen from env vars. No test here calls a real AI provider.
import re
import time
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import openai
import pytest
from anthropic.types import ThinkingBlock, ToolUseBlock

from app.core.settings import get_settings
from app.modules.agent import ai as ai_module
from app.modules.agent.adapters.claude import ClaudeAI
from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.adapters.groq import GroqAI
from app.modules.agent.adapters.openai_api import OpenAIAI
from app.modules.agent.ai import (
    AI_MAX_TOKENS,
    AIConfigError,
    AIFailed,
    AIReply,
    ToolCall,
    ToolSpec,
    ToolStep,
    Turn,
    as_chat,
    get_ai,
    temperature_for,
)

APP_DIR = Path(__file__).resolve().parents[2] / "app"
# One tool definition for the tool tests (story 6.4).
SPEC = ToolSpec("list_services", "List the Services.", {"type": "object", "properties": {}})
# A time limit for calls whose limit the test does not check.
T = 5.0


@pytest.fixture
def env(monkeypatch):
    """Set env vars for Settings; the caches are cleared before and after each test."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused/unused")
    monkeypatch.setenv("REDIS_URL", "redis://unused:6379/0")
    for name in ("APP_ENV", "AI_PROVIDER", "AI_MODEL", "GROQ_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    get_ai.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()
    get_ai.cache_clear()


# ---------------------------------------------------------------- FakeAI and as_chat


def test_fake_ai_answers_all_customer_turns_since_last_reply():
    turns = [Turn("customer", "a"), Turn("business", "b"), Turn("customer", "c"), Turn("customer", "d")]
    assert FakeAI().reply("system", turns, timeout_seconds=T).text == "Fake reply: c | d"


def test_fake_ai_reports_usage():
    # Words stand in for tokens: in = system + every turn, out = the reply. Same input, same count.
    reply = FakeAI().reply("one two", [Turn("customer", "a b c")], timeout_seconds=T)
    assert reply == AIReply("Fake reply: a b c", 5, 5)


def test_fake_ai_calls_on_reply_hook():
    calls = []
    FakeAI(on_reply=lambda: calls.append(1)).reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert calls == [1]


def test_fake_ai_times_out_like_a_real_client():
    # Story 6.2: a slow Fake stops at the time limit and fails, like a real client would.
    started = time.monotonic()
    with pytest.raises(AIFailed):
        FakeAI(delay_seconds=1).reply("system", [Turn("customer", "hi")], timeout_seconds=0.1)
    assert time.monotonic() - started < 0.5


# Story 6.4: a FakeAI with a script asks for those tools, in order, then answers with text.
LIST_SERVICES = ToolCall("c1", "list_services", {})


def test_fake_ai_follows_its_script_then_answers():
    fake = FakeAI(script=[LIST_SERVICES])
    turns = [Turn("customer", "hi")]
    first = fake.reply("system", turns, timeout_seconds=T, tools=[SPEC])
    assert first.tool_call == LIST_SERVICES
    assert first.text == ""
    second = fake.reply("system", turns, timeout_seconds=T, tools=[SPEC], steps=[ToolStep(LIST_SERVICES, "[]")])
    assert second.tool_call is None
    assert second.text.startswith("Fake reply:")


def test_fake_ai_never_calls_a_tool_when_not_allowed():
    reply = FakeAI(script=[LIST_SERVICES]).reply(
        "system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC], may_call_tools=False
    )
    assert reply.tool_call is None
    assert reply.text.startswith("Fake reply:")


# ---------------------------------------------------------------- the fake-book command (Story 8.4)
# E2E tests type this line on the Chat Page, so a FakeAI chat can reach a Booking Request.
AC_ID = "11111111-1111-1111-1111-111111111111"
BOOK_SYSTEM = f"Services:\n- {AC_ID}: AC service\n- 22222222-2222-2222-2222-222222222222: Tap repair"
SAVE = ToolSpec("save_booking_details", "Save details.", {"type": "object", "properties": {}})
HAND_OFF = ToolSpec("hand_off", "Hand off.", {"type": "object", "properties": {}})
BOOK_LINE = "fake-book: name=Asha; phone=9876543210; address=12 MG Road; problem=AC not cooling; service=AC service"


def _book(text: str, **kwargs) -> AIReply:
    options = {"tools": [SAVE, HAND_OFF]} | kwargs
    return FakeAI().reply(BOOK_SYSTEM, [Turn("customer", text)], timeout_seconds=T, **options)


def test_fake_book_asks_for_save_tool():
    reply = _book(BOOK_LINE)
    assert reply.tool_call is not None
    assert reply.tool_call.name == "save_booking_details"
    assert reply.tool_call.arguments == {
        "name": "Asha",
        "phone": "9876543210",
        "address": "12 MG Road",
        "problem": "AC not cooling",
        "service_id": AC_ID,
    }


def test_fake_book_matches_service_name_ignoring_case_and_spaces():
    reply = _book("fake-book: name=Asha; service=  ac   SERVICE ")
    assert reply.tool_call is not None
    assert reply.tool_call.arguments == {"name": "Asha", "service_id": AC_ID}


def test_fake_book_drops_unknown_service_and_keys():
    reply = _book("fake-book: name=Asha; service=Plumbing; colour=red")
    assert reply.tool_call is not None
    assert reply.tool_call.arguments == {"name": "Asha"}


def test_fake_book_after_tool_step_echoes():
    call = ToolCall("fake-book", "save_booking_details", {})
    reply = _book(BOOK_LINE, steps=[ToolStep(call, "{}")])
    assert reply.tool_call is None
    assert reply.text.startswith("Fake reply: fake-book:")


@pytest.mark.parametrize("options", [{"tools": [HAND_OFF]}, {"may_call_tools": False}])
def test_fake_book_without_save_tool_offered_echoes(options):
    reply = _book(BOOK_LINE, **options)
    assert reply.tool_call is None
    assert reply.text.startswith("Fake reply:")


def test_fake_book_in_an_older_turn_does_nothing():
    turns = [Turn("customer", BOOK_LINE), Turn("business", "ok"), Turn("customer", "(tapped the Accept button)")]
    reply = FakeAI().reply(BOOK_SYSTEM, turns, timeout_seconds=T, tools=[SAVE, HAND_OFF])
    assert reply.tool_call is None
    assert reply.text == "Fake reply: (tapped the Accept button)"


def test_as_chat_drops_leading_business_and_merges_neighbours():
    turns = [Turn("business", "x"), Turn("customer", "a"), Turn("customer", "b"), Turn("business", "y")]
    assert as_chat(turns) == [Turn("customer", "a\nb"), Turn("business", "y")]


# ---------------------------------------------------------------- choosing the provider


@pytest.mark.parametrize(("provider", "model"), [(None, "fake"), ("fake", None)])
def test_get_ai_needs_provider_and_model(env, provider, model):
    if provider:
        env.setenv("AI_PROVIDER", provider)
    if model:
        env.setenv("AI_MODEL", model)
    with pytest.raises(AIConfigError):
        get_ai()


def test_get_ai_picks_fake(env):
    env.setenv("AI_PROVIDER", "fake")
    env.setenv("AI_MODEL", "fake")
    assert isinstance(get_ai(), FakeAI)


@pytest.mark.parametrize("app_env", [None, "staging", "production", "demo"])
def test_groq_refuses_outside_local_and_dev(env, app_env):
    # The demo runs OpenAI now (paid, no training on our data), so Groq's free tier is back to
    # local and dev only, with fake data (AD-11). Anything else refuses (fail closed).
    if app_env:
        env.setenv("APP_ENV", app_env)
    with pytest.raises(AIConfigError):
        GroqAI("some-model", client=SimpleNamespace())


@pytest.mark.parametrize("app_env", ["local", "dev"])
def test_groq_starts_in_local_and_dev(env, app_env):
    env.setenv("APP_ENV", app_env)
    assert GroqAI("some-model", client=SimpleNamespace()).model_id == "some-model"


def test_get_ai_picks_openai(env):
    env.setenv("AI_PROVIDER", "openai")
    env.setenv("AI_MODEL", "gpt-6-luna")
    env.setenv("OPENAI_API_KEY", "sk-test-not-real")
    assert isinstance(get_ai(), OpenAIAI)


# ---------------------------------------------------------------- the Claude adapter


class StubMessages:
    """Records the call and returns a fixed answer, like client.messages."""

    def __init__(self, response=None, error=None):
        self.calls, self.response, self.error = [], response, error

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


def _response(text, stop_reason="end_turn", input_tokens=12, output_tokens=3):
    usage = SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens)
    return SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)], usage=usage)


def test_claude_reports_usage():
    # Story 6.3: the port carries the token counts, so the cost can be worked out.
    ai = ClaudeAI("claude-test", client=SimpleNamespace(messages=StubMessages(_response("Namaste!"))))
    assert ai.reply("system", [Turn("customer", "hi")], timeout_seconds=T) == AIReply("Namaste!", 12, 3)


def test_claude_failure_keeps_usage():
    # A reply cut off at the limit is still billed: the failure keeps the token counts.
    response = _response("Your AC repair will", stop_reason="max_tokens", input_tokens=10, output_tokens=4096)
    ai = ClaudeAI("claude-test", client=SimpleNamespace(messages=StubMessages(response)))
    with pytest.raises(AIFailed) as caught:
        ai.reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert (str(caught.value), caught.value.input_tokens, caught.value.output_tokens) == ("max_tokens", 10, 4096)


def test_claude_sends_system_and_chat_turns():
    messages = StubMessages(_response("Namaste!"))
    ai = ClaudeAI("claude-test", client=SimpleNamespace(messages=messages))
    turns = [Turn("customer", "hi"), Turn("business", "hello"), Turn("customer", "AC repair?")]
    assert ai.reply("You are the assistant.", turns, timeout_seconds=T).text == "Namaste!"
    call = messages.calls[0]
    assert call["model"] == "claude-test"
    assert call["system"] == "You are the assistant."
    assert call["max_tokens"] == AI_MAX_TOKENS["claude"] == 4096  # room for thinking (Haiku 5.5 thinks by default)
    assert [m["role"] for m in call["messages"]] == ["user", "assistant", "user"]
    assert "output_config" not in call  # not every model takes an effort setting


def test_claude_passes_time_left_as_request_timeout():
    # Story 6.2: the call may use only the turn's time left; connecting keeps its own 2 s limit.
    messages = StubMessages(_response("Namaste!"))
    ClaudeAI("claude-test", client=SimpleNamespace(messages=messages)).reply(
        "system", [Turn("customer", "hi")], timeout_seconds=4.5
    )
    timeout = messages.calls[0]["timeout"]
    assert (timeout.read, timeout.connect) == (4.5, 2.0)


def test_claude_connect_limit_never_exceeds_time_left():
    messages = StubMessages(_response("Namaste!"))
    ClaudeAI("claude-test", client=SimpleNamespace(messages=messages)).reply(
        "system", [Turn("customer", "hi")], timeout_seconds=1.2
    )
    assert messages.calls[0]["timeout"].connect == 1.2


@pytest.mark.parametrize(
    "messages",
    [
        StubMessages(_response("No.", stop_reason="refusal")),
        StubMessages(_response("   ")),
        StubMessages(error=anthropic.APIConnectionError(request=None)),
        StubMessages(_response("Your AC repair will", stop_reason="max_tokens")),
    ],
    ids=["refusal", "blank", "api_error", "max_tokens"],
)
def test_claude_refusal_blank_or_api_error_fails(messages):
    ai = ClaudeAI("claude-test", client=SimpleNamespace(messages=messages))
    with pytest.raises(AIFailed):
        ai.reply("system", [Turn("customer", "hi")], timeout_seconds=T)


# ---------------------------------------------------------------- tools over Claude (story 6.4)
# Real SDK block types, so the adapter's replay copy is built the way it is in production.
THINKING = ThinkingBlock(type="thinking", thinking="", signature="sig-1")
TOOL_USE = ToolUseBlock(type="tool_use", id="toolu_1", name="list_services", input={})


def _tool_response(*blocks, stop_reason="tool_use"):
    usage = SimpleNamespace(input_tokens=12, output_tokens=3)
    return SimpleNamespace(stop_reason=stop_reason, content=list(blocks), usage=usage)


def _claude(messages):
    return ClaudeAI("claude-test", client=SimpleNamespace(messages=messages))


def test_claude_sends_tools_once_and_one_at_a_time():
    messages = StubMessages(_response("Namaste!"))
    _claude(messages).reply("system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC])
    call = messages.calls[0]
    assert call["tools"] == [{"name": SPEC.name, "description": SPEC.description, "input_schema": SPEC.parameters}]
    assert call["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}  # one at a time (AR-13)


def test_claude_without_tools_sends_no_tool_fields():
    messages = StubMessages(_response("Namaste!"))
    _claude(messages).reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert not {"tools", "tool_choice"} & messages.calls[0].keys()


def test_claude_tools_off_sets_tool_choice_none():
    messages = StubMessages(_response("Namaste!"))
    _claude(messages).reply("system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC], may_call_tools=False)
    assert messages.calls[0]["tool_choice"] == {"type": "none"}


def test_claude_returns_the_tool_call_with_its_original_blocks():
    messages = StubMessages(_tool_response(THINKING, TOOL_USE))
    reply = _claude(messages).reply("system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC])
    assert reply.tool_call == ToolCall("toolu_1", "list_services", {})
    assert reply.text == ""
    assert (reply.input_tokens, reply.output_tokens) == (12, 3)
    # The thinking block is kept: Claude needs it back unchanged in the next call.
    assert reply.tool_call.replay == [THINKING.model_dump(exclude_none=True), TOOL_USE.model_dump(exclude_none=True)]


def test_claude_finds_a_tool_call_whatever_the_stop_reason():
    messages = StubMessages(_tool_response(TOOL_USE, stop_reason="end_turn"))
    reply = _claude(messages).reply("system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC])
    assert reply.tool_call.name == "list_services"


def test_claude_replays_the_original_blocks_and_the_tool_result():
    first = _claude(StubMessages(_tool_response(THINKING, TOOL_USE))).reply(
        "system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC]
    )
    messages = StubMessages(_response("Thanks!"))
    _claude(messages).reply(
        "system",
        [Turn("customer", "hi")],
        timeout_seconds=T,
        tools=[SPEC],
        steps=[ToolStep(first.tool_call, '{"error": "unknown tool"}', is_error=True)],
    )
    assistant, result = messages.calls[0]["messages"][-2:]
    assert assistant == {"role": "assistant", "content": first.tool_call.replay}  # thinking unchanged
    assert result == {
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "toolu_1", "content": '{"error": "unknown tool"}', "is_error": True}
        ],
    }


def test_claude_tool_call_when_not_allowed_fails():
    messages = StubMessages(_tool_response(TOOL_USE))
    with pytest.raises(AIFailed, match="tool call not allowed") as caught:
        _claude(messages).reply(
            "system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC], may_call_tools=False
        )
    assert caught.value.input_tokens == 12  # still billed


# ---------------------------------------------------------------- the Groq adapter


# Token counts a stub Groq answer reports (story 6.3).
GROQ_USAGE = SimpleNamespace(prompt_tokens=7, completion_tokens=2)


class StubCompletions:
    """Records the call and returns a fixed answer, like client.chat.completions."""

    def __init__(self, text, finish_reason="stop", usage=GROQ_USAGE, tool_calls=None):
        self.calls, self.text, self.finish_reason, self.usage = [], text, finish_reason, usage
        self.tool_calls = tool_calls

    def create(self, **kwargs):
        self.calls.append(kwargs)
        message = SimpleNamespace(content=self.text, tool_calls=self.tool_calls)
        choice = SimpleNamespace(finish_reason=self.finish_reason, message=message)
        return SimpleNamespace(choices=[choice], usage=self.usage)


def _function_call(call_id, name, arguments):
    """One tool call the way the openai SDK returns it (arguments are a JSON string)."""
    return SimpleNamespace(id=call_id, type="function", function=SimpleNamespace(name=name, arguments=arguments))


def _groq(env, completions):
    env.setenv("APP_ENV", "local")
    return GroqAI("groq-test", client=SimpleNamespace(chat=SimpleNamespace(completions=completions)))


def test_groq_sends_system_then_chat_turns(env):
    completions = StubCompletions("Namaste!")
    turns = [Turn("customer", "hi"), Turn("business", "hello"), Turn("customer", "AC repair?")]
    assert _groq(env, completions).reply("You are the assistant.", turns, timeout_seconds=T).text == "Namaste!"
    messages = completions.calls[0]["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[0]["content"] == "You are the assistant."


def test_groq_reports_usage(env):
    # OpenAI-style names: prompt_tokens in, completion_tokens out.
    reply = _groq(env, StubCompletions("Namaste!")).reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert reply == AIReply("Namaste!", 7, 2)


def test_groq_without_usage_counts_zero(env):
    completions = StubCompletions("Namaste!", usage=None)
    reply = _groq(env, completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert (reply.input_tokens, reply.output_tokens) == (0, 0)


def test_groq_cut_off_keeps_usage(env):
    usage = SimpleNamespace(prompt_tokens=9, completion_tokens=4)
    completions = StubCompletions("Your AC", finish_reason="length", usage=usage)
    with pytest.raises(AIFailed) as caught:
        _groq(env, completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert (caught.value.input_tokens, caught.value.output_tokens) == (9, 4)


def test_groq_passes_time_left_as_request_timeout(env):
    completions = StubCompletions("Namaste!")
    _groq(env, completions).reply("system", [Turn("customer", "hi")], timeout_seconds=4.5)
    timeout = completions.calls[0]["timeout"]
    assert (timeout.read, timeout.connect) == (4.5, 2.0)


@pytest.mark.parametrize(
    "completions",
    [StubCompletions("   "), StubCompletions("Your AC repair will", finish_reason="length")],
    ids=["blank", "length"],
)
def test_groq_blank_or_cut_off_fails(env, completions):
    # "length" is Groq's (OpenAI's) word for "hit the token limit": the reply is cut off.
    with pytest.raises(AIFailed):
        _groq(env, completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T)


# ---------------------------------------------------------------- the OpenAI adapter (the demo)


class FailingCompletions:
    """Like client.chat.completions, but the call fails the way the openai SDK fails."""

    def create(self, **kwargs):
        raise openai.APIConnectionError(request=None)


def _openai(completions):
    return OpenAIAI("gpt-test", client=SimpleNamespace(chat=SimpleNamespace(completions=completions)))


def test_openai_sends_system_turns_token_limit_and_no_reasoning(env):
    completions = StubCompletions("Namaste!")
    reply = _openai(completions).reply("You are the assistant.", [Turn("customer", "hi")], timeout_seconds=T)
    assert reply == AIReply("Namaste!", 7, 2)
    call = completions.calls[0]
    assert call["model"] == "gpt-test"
    assert [m["role"] for m in call["messages"]] == ["system", "user"]
    # Reasoning models count their thinking against this limit; OpenAI's newer name for it.
    assert call["max_completion_tokens"] == AI_MAX_TOKENS["openai"]
    assert "max_tokens" not in call
    # No thinking for a 1-3 sentence chat reply: fast inside the 15 s turn, and cheaper.
    assert call["reasoning_effort"] == "none"


def test_openai_passes_time_left_as_request_timeout(env):
    completions = StubCompletions("Namaste!")
    _openai(completions).reply("system", [Turn("customer", "hi")], timeout_seconds=4.5)
    timeout = completions.calls[0]["timeout"]
    assert (timeout.read, timeout.connect) == (4.5, 2.0)


def test_openai_cut_off_keeps_usage(env):
    usage = SimpleNamespace(prompt_tokens=9, completion_tokens=4)
    with pytest.raises(AIFailed) as caught:
        _openai(StubCompletions("Your AC", finish_reason="length", usage=usage)).reply(
            "system", [Turn("customer", "hi")], timeout_seconds=T
        )
    assert (caught.value.input_tokens, caught.value.output_tokens) == (9, 4)


@pytest.mark.parametrize(
    "completions",
    [StubCompletions("   "), StubCompletions("Your AC", finish_reason="length"), FailingCompletions()],
    ids=["blank", "length", "api_error"],
)
def test_openai_blank_cut_off_or_api_error_fails(env, completions):
    with pytest.raises(AIFailed):
        _openai(completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T)


@pytest.mark.parametrize(
    ("raw", "kept"),
    [
        # Seen on gpt-6-luna (2027-01-02): one answer holds the same text twice, with a line break between.
        (
            "The team can answer that. Shall I ask?\nThe team can answer that. Shall I ask?",
            "The team can answer that. Shall I ask?",
        ),
        ("नमस्ते! टीम बता सकती है।\n\nनमस्ते! टीम बता सकती है।\n\nनमस्ते! टीम बता सकती है।", "नमस्ते! टीम बता सकती है।"),
        (
            "Thanks, Riya.\nWhat is your address?\nThanks, Riya.\nWhat is your address?",
            "Thanks, Riya.\nWhat is your address?",
        ),
        # Not the whole text twice: kept as it is.
        ("Thanks, Riya.\nWhat is your address?", "Thanks, Riya.\nWhat is your address?"),
        ("Thanks. Thanks.", "Thanks. Thanks."),
        ("Thanks.\nThanks. What is your address?", "Thanks.\nThanks. What is your address?"),
    ],
)
def test_openai_answer_written_twice_is_kept_once(env, raw, kept):
    reply = _openai(StubCompletions(raw)).reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert reply.text == kept


# ---------------------------------------------------------------- tools over chat completions (story 6.4)
SAVE = ToolCall("call_1", "save_booking_details", {"address": "Flat 4"})


def test_chat_completions_sends_function_tools_one_at_a_time(env):
    completions = StubCompletions("Namaste!")
    _openai(completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC])
    call = completions.calls[0]
    assert call["tools"] == [
        {
            "type": "function",
            "function": {"name": SPEC.name, "description": SPEC.description, "parameters": SPEC.parameters},
        }
    ]
    assert call["parallel_tool_calls"] is False  # one tool call at a time (AR-13)
    assert call["tool_choice"] == "auto"


def test_chat_completions_without_tools_sends_no_tool_fields(env):
    completions = StubCompletions("Namaste!")
    _openai(completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert not {"tools", "tool_choice", "parallel_tool_calls"} & completions.calls[0].keys()


def test_chat_completions_tools_off_sets_tool_choice_none(env):
    completions = StubCompletions("Namaste!")
    _openai(completions).reply(
        "system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC], may_call_tools=False
    )
    assert completions.calls[0]["tool_choice"] == "none"


def test_chat_completions_sends_steps_as_tool_messages(env):
    completions = StubCompletions("Thanks!")
    _openai(completions).reply(
        "system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC], steps=[ToolStep(SAVE, '{"saved": []}')]
    )
    assistant, tool = completions.calls[0]["messages"][-2:]
    assert assistant == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": SAVE.name, "arguments": '{"address": "Flat 4"}'}}
        ],
    }
    assert tool == {"role": "tool", "tool_call_id": "call_1", "content": '{"saved": []}'}


def test_chat_completions_returns_the_first_tool_call(env):
    # Even if the provider ignores parallel_tool_calls and sends two, we take the first only.
    calls = [_function_call("call_1", "list_services", "{}"), _function_call("call_2", "get_working_hours", "{}")]
    completions = StubCompletions(None, finish_reason="tool_calls", tool_calls=calls)
    reply = _openai(completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC])
    assert reply.tool_call == ToolCall("call_1", "list_services", {})
    assert reply.text == ""
    assert (reply.input_tokens, reply.output_tokens) == (7, 2)


def test_chat_completions_finds_a_tool_call_whatever_the_finish_reason(env):
    calls = [_function_call("call_1", "list_services", "{}")]
    completions = StubCompletions(None, finish_reason="stop", tool_calls=calls)
    reply = _openai(completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC])
    assert reply.tool_call.name == "list_services"


@pytest.mark.parametrize("arguments", ["not json", "[1, 2]"], ids=["not_json", "not_an_object"])
def test_chat_completions_bad_tool_arguments_fail(env, arguments):
    calls = [_function_call("call_1", "save_booking_details", arguments)]
    completions = StubCompletions(None, finish_reason="tool_calls", tool_calls=calls)
    with pytest.raises(AIFailed, match="bad tool arguments") as caught:
        _openai(completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC])
    assert caught.value.input_tokens == 7  # still billed


def test_chat_completions_tool_call_when_not_allowed_fails(env):
    calls = [_function_call("call_1", "list_services", "{}")]
    completions = StubCompletions(None, finish_reason="tool_calls", tool_calls=calls)
    with pytest.raises(AIFailed, match="tool call not allowed"):
        _openai(completions).reply(
            "system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC], may_call_tools=False
        )


def test_openai_tool_call_keeps_reasoning_effort_none(env):
    # gpt-6-luna takes tools on chat completions only with reasoning_effort "none".
    completions = StubCompletions("Namaste!")
    _openai(completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC])
    assert completions.calls[0]["reasoning_effort"] == "none"


def test_groq_passes_tools_through(env):
    completions = StubCompletions("Namaste!")
    _groq(env, completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T, tools=[SPEC])
    assert completions.calls[0]["tools"][0]["function"]["name"] == SPEC.name
    assert "reasoning_effort" not in completions.calls[0]


@pytest.mark.parametrize("app_env", [None, "demo", "staging", "production"])
def test_openai_starts_in_any_env_with_its_key(env, app_env):
    # A paid provider with no training on API data, like Claude: no APP_ENV gate.
    if app_env:
        env.setenv("APP_ENV", app_env)
    env.setenv("OPENAI_API_KEY", "sk-test-not-real")
    assert OpenAIAI("gpt-test").client.api_key == "sk-test-not-real"


# ---------------------------------------------------------------- the adapter rule (AR-16)


def test_only_adapters_import_provider_sdks():
    adapters = APP_DIR / "modules" / "agent" / "adapters"
    pattern = re.compile(r"^\s*(import|from)\s+(anthropic|openai)\b", re.MULTILINE)
    offenders = [
        str(path.relative_to(APP_DIR))
        for path in APP_DIR.rglob("*.py")
        if adapters not in path.parents and pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


# ---------------------------------------------------------------- review follow-ups (OpenAI branch)


class NotFoundCompletions:
    """The demo's real failure: the provider no longer knows the model (HTTP 404)."""

    def create(self, **kwargs):
        request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
        raise openai.NotFoundError("model not found", response=httpx.Response(404, request=request), body=None)


def test_openai_unknown_model_fails_with_class_name_only(env):
    # Regression (Groq retired the demo's model): a 404 becomes AIFailed, so the Customer gets
    # the FR-22 fallback, and only the class name is kept, never provider text (AD-13).
    with pytest.raises(AIFailed) as caught:
        _openai(NotFoundCompletions()).reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert str(caught.value) == "NotFoundError"


def test_openai_never_retries(env):
    # AR-12: one try per turn; a retry could run past the 15 s turn.
    env.setenv("OPENAI_API_KEY", "sk-test-not-real")
    assert OpenAIAI("gpt-test").client.max_retries == 0


def test_groq_sends_new_token_limit_name_and_no_reasoning_setting(env):
    # The call is shared with OpenAI: Groq also gets max_completion_tokens, and no reasoning_effort.
    completions = StubCompletions("Namaste!")
    _groq(env, completions).reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    call = completions.calls[0]
    assert call["max_completion_tokens"] == AI_MAX_TOKENS["groq"]
    assert "max_tokens" not in call
    assert "reasoning_effort" not in call


# ---------------------------------------------------------------- a missing key (story 10.1)


@pytest.mark.parametrize("key", [None, ""])
@pytest.mark.parametrize(
    ("provider", "model", "key_name"),
    [
        ("openai", "gpt-6-luna", "OPENAI_API_KEY"),
        ("claude", "claude-haiku-5-5", "ANTHROPIC_API_KEY"),
        ("groq", "some-model", "GROQ_API_KEY"),
    ],
)
def test_get_ai_refuses_a_missing_or_blank_key(env, provider, model, key_name, key):
    # Without this, a blank key fails only at the first call, and a missing Groq key makes the
    # openai SDK send OPENAI_API_KEY to Groq.
    env.setenv("APP_ENV", "local")
    env.setenv("AI_PROVIDER", provider)
    env.setenv("AI_MODEL", model)
    env.delenv("ANTHROPIC_API_KEY", raising=False)
    env.setenv("OPENAI_API_KEY", "sk-test-not-real")
    if key is None:
        env.delenv(key_name, raising=False)
    else:
        env.setenv(key_name, key)
    with pytest.raises(AIConfigError):
        get_ai()


# ---------------------------------------------------------------- the monthly budget needs prices (story 6.10)


@pytest.mark.parametrize("provider", ["openai", "claude"])
def test_get_ai_refuses_a_paid_model_with_no_price(env, provider):
    # A model with no price would cost $0 in our counter, so the budget could never stop it.
    env.setenv("AI_PROVIDER", provider)
    env.setenv("AI_MODEL", "no-such-model")
    env.setenv("OPENAI_API_KEY", "sk-test-not-real")
    with pytest.raises(AIConfigError):
        get_ai()


@pytest.mark.parametrize(("provider", "app_env"), [("groq", "local"), ("fake", None)])
def test_get_ai_allows_free_providers_with_no_price(env, provider, app_env):
    # Groq's free tier and the fake AI send no bill, so they need no price.
    env.setenv("AI_PROVIDER", provider)
    env.setenv("AI_MODEL", "no-such-model")
    env.setenv("GROQ_API_KEY", "gsk-test-not-real")
    if app_env:
        env.setenv("APP_ENV", app_env)
    assert get_ai().model_id in {"no-such-model", "fake"}


def test_each_adapter_knows_its_output_limit(env):
    # metered.py reserves money for the most tokens a call can write: the adapter's own limit.
    env.setenv("APP_ENV", "local")
    assert ClaudeAI("claude-haiku-5-5", client=SimpleNamespace()).max_output_tokens == AI_MAX_TOKENS["claude"]
    assert OpenAIAI("gpt-6-luna", client=SimpleNamespace()).max_output_tokens == AI_MAX_TOKENS["openai"]
    assert GroqAI("some-model", client=SimpleNamespace()).max_output_tokens == AI_MAX_TOKENS["groq"]
    assert FakeAI().max_output_tokens == 0  # no bill


# ---------------------------------------------------------------- unknown bill (story 6.10 review)
# A connection error or a timeout may come AFTER the provider got the request: it may still bill
# it, and we have no token counts. bill_unknown tells the wallet to keep the whole reserve.


def test_claude_timeout_has_an_unknown_bill():
    ai = ClaudeAI(
        "claude-test", client=SimpleNamespace(messages=StubMessages(error=anthropic.APITimeoutError(request=None)))
    )
    with pytest.raises(AIFailed) as caught:
        ai.reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert caught.value.bill_unknown is True


def test_claude_refusal_has_a_known_bill():
    ai = ClaudeAI("claude-test", client=SimpleNamespace(messages=StubMessages(_response("No.", stop_reason="refusal"))))
    with pytest.raises(AIFailed) as caught:
        ai.reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert caught.value.bill_unknown is False


def test_openai_connection_error_has_an_unknown_bill(env):
    with pytest.raises(AIFailed) as caught:
        _openai(FailingCompletions()).reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert caught.value.bill_unknown is True


# ---------------------------------------------------------------- temperature 0 (Story 7.2, AD-17)


def test_temperature_for_listed_model_is_zero():
    # gpt-6-luna (thinking off) accepts a temperature: 0 keeps its answers steady for evals.
    assert temperature_for("gpt-6-luna") == 0.0


def test_temperature_for_unlisted_model_is_none():
    # A thinking model (Claude) refuses a changed temperature: send none, the provider's default.
    assert temperature_for("claude-haiku-5-5") is None


def test_openai_listed_model_sends_temperature_zero(env):
    completions = StubCompletions("Namaste!")
    ai = OpenAIAI("gpt-6-luna", client=SimpleNamespace(chat=SimpleNamespace(completions=completions)))
    ai.reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert completions.calls[0]["temperature"] == 0.0
    assert ai.temperature == 0.0  # the eval result records it


def test_chat_completions_unlisted_model_sends_no_temperature(env):
    completions = StubCompletions("Namaste!")
    ai = _groq(env, completions)
    ai.reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert "temperature" not in completions.calls[0]
    assert ai.temperature is None


def test_claude_unlisted_model_sends_no_temperature():
    messages = StubMessages(_response("Namaste!"))
    ai = _claude(messages)
    ai.reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert "temperature" not in messages.calls[0]
    assert ai.temperature is None


def test_claude_listed_model_sends_temperature_zero(monkeypatch):
    monkeypatch.setattr(ai_module, "ZERO_TEMPERATURE_MODELS", frozenset({"claude-test"}))
    messages = StubMessages(_response("Namaste!"))
    _claude(messages).reply("system", [Turn("customer", "hi")], timeout_seconds=T)
    assert messages.calls[0]["temperature"] == 0.0


def test_fake_ai_temperature_is_zero():
    assert FakeAI().temperature == 0.0


def test_fake_book_with_spaces_before_it_still_asks_for_save_tool():
    reply = _book("   " + BOOK_LINE)
    assert reply.tool_call is not None
    assert reply.tool_call.name == "save_booking_details"
    assert reply.tool_call.arguments == {
        "name": "Asha",
        "phone": "9876543210",
        "address": "12 MG Road",
        "problem": "AC not cooling",
        "service_id": AC_ID,
    }


# ---------------------------------------------------------------- the fake-ask command (Story 10.2)
# An E2E test types this line on the Ask page, so FakeAI can fill in the report request.
REPORT = ToolSpec("make_report", "Say what to count.", {"type": "object", "properties": {}})


def _fake_ask(text: str, tools=(REPORT,)) -> AIReply:
    return FakeAI().reply("system", [Turn("customer", text)], timeout_seconds=T, tools=tools)


def test_fake_ask_fills_in_the_report_request():
    reply = _fake_ask("fake-ask: topic=completed_jobs; period=this_month; colour=red")
    assert reply.tool_call is not None
    assert reply.tool_call.name == "make_report"
    assert reply.tool_call.arguments == {"topic": "completed_jobs", "period": {"kind": "this_month"}}


def test_fake_ask_without_a_period():
    reply = _fake_ask("fake-ask: topic=new_conversations")
    assert reply.tool_call is not None
    assert reply.tool_call.arguments == {"topic": "new_conversations"}


@pytest.mark.parametrize(
    ("text", "tools"),
    [("fake-ask: topic=completed_jobs", ()), ("fake-ask: topic=completed_jobs", (SAVE,)), ("How many?", (REPORT,))],
)
def test_no_report_without_the_tool_or_the_command(text, tools):
    reply = _fake_ask(text, tools)
    assert reply.tool_call is None
    assert reply.text == f"Fake reply: {text}"
