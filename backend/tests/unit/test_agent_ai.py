# Unit tests for the AI port (story 6.1, AD-11): the Fake, Claude and Groq adapters, and how
# the provider is chosen from env vars. No test here calls a real AI provider.
import re
import time
from pathlib import Path
from types import SimpleNamespace

import anthropic
import pytest

from app.core.settings import get_settings
from app.modules.agent.adapters.claude import ClaudeAI
from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.adapters.groq import GroqAI
from app.modules.agent.ai import AIConfigError, AIFailed, Turn, as_chat, get_ai

APP_DIR = Path(__file__).resolve().parents[2] / "app"
# A time limit for calls whose limit the test does not check.
T = 5.0


@pytest.fixture
def env(monkeypatch):
    """Set env vars for Settings; the caches are cleared before and after each test."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused/unused")
    monkeypatch.setenv("REDIS_URL", "redis://unused:6379/0")
    for name in ("APP_ENV", "AI_PROVIDER", "AI_MODEL", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    get_ai.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()
    get_ai.cache_clear()


# ---------------------------------------------------------------- FakeAI and as_chat


def test_fake_ai_answers_all_customer_turns_since_last_reply():
    turns = [Turn("customer", "a"), Turn("business", "b"), Turn("customer", "c"), Turn("customer", "d")]
    assert FakeAI().reply("system", turns, timeout_seconds=T) == "Fake reply: c | d"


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


@pytest.mark.parametrize("app_env", [None, "demo", "staging"])
def test_groq_refuses_outside_local_and_dev(env, app_env):
    if app_env:
        env.setenv("APP_ENV", app_env)
    with pytest.raises(AIConfigError):
        GroqAI("some-model", client=SimpleNamespace())


@pytest.mark.parametrize("app_env", ["local", "dev"])
def test_groq_starts_in_local_and_dev(env, app_env):
    env.setenv("APP_ENV", app_env)
    assert GroqAI("some-model", client=SimpleNamespace()).model_id == "some-model"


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


def _response(text, stop_reason="end_turn"):
    return SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)])


def test_claude_sends_system_and_chat_turns():
    messages = StubMessages(_response("Namaste!"))
    ai = ClaudeAI("claude-test", client=SimpleNamespace(messages=messages))
    turns = [Turn("customer", "hi"), Turn("business", "hello"), Turn("customer", "AC repair?")]
    assert ai.reply("You are the assistant.", turns, timeout_seconds=T) == "Namaste!"
    call = messages.calls[0]
    assert call["model"] == "claude-test"
    assert call["system"] == "You are the assistant."
    assert call["max_tokens"] == 1024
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


# ---------------------------------------------------------------- the Groq adapter


class StubCompletions:
    """Records the call and returns a fixed answer, like client.chat.completions."""

    def __init__(self, text, finish_reason="stop"):
        self.calls, self.text, self.finish_reason = [], text, finish_reason

    def create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(finish_reason=self.finish_reason, message=SimpleNamespace(content=self.text))
        return SimpleNamespace(choices=[choice])


def _groq(env, completions):
    env.setenv("APP_ENV", "local")
    return GroqAI("groq-test", client=SimpleNamespace(chat=SimpleNamespace(completions=completions)))


def test_groq_sends_system_then_chat_turns(env):
    completions = StubCompletions("Namaste!")
    turns = [Turn("customer", "hi"), Turn("business", "hello"), Turn("customer", "AC repair?")]
    assert _groq(env, completions).reply("You are the assistant.", turns, timeout_seconds=T) == "Namaste!"
    messages = completions.calls[0]["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[0]["content"] == "You are the assistant."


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
