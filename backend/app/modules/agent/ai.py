# The AI port (story 6.1, AD-11, NFR-9): the ONE shape every AI provider plugs into.
#
# A "port" is a fixed interface the rest of the code talks to. An "adapter" is one file per
# provider that fits that provider's SDK to the port: adapters/claude.py, openai_api.py, groq.py,
# fake.py (openai_api.py and groq.py share chat_completions.py).
# Only adapter files import a provider SDK (a unit test checks this), so changing the provider
# is an env var change, never a change to the booking logic.
#
# Which adapter runs: AI_PROVIDER (claude | openai | groq | fake) and AI_MODEL (the exact model id).
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Literal, Protocol

from app.core.settings import get_settings
from app.modules.agent.pricing import has_price

# Each AI call's time limit comes from the caller: the turn's time left (agent/reply.py,
# story 6.2). Connecting gets at most this much of it.
CONNECT_SECONDS = 2.0
# The most tokens one AI call may WRITE, per provider (story 6.10). A chat reply is 1-3 sentences;
# the limit only stops a runaway answer. It also sets the worst-case cost that metered.py reserves
# from the monthly wallet, so a smaller limit keeps the reserve small and true.
# - claude: room for hidden thinking. Haiku 5.5 thinks by default, and thinking tokens count
#   against this limit (story 6.3). Too low, and a short reply gets cut off and fails.
# - openai: runs with reasoning_effort "none" (no thinking), so a reply or one tool call fits.
# - groq: free tier; the same size as OpenAI.
AI_MAX_TOKENS: dict[str, int] = {"claude": 4096, "openai": 1024, "groq": 1024}

# Temperature 0 (Story 7.2, AD-17). "Temperature" sets how random the AI's word choice is; at 0 the
# same input gives (nearly) the same answer, so eval scores are steady from run to run.
# Production uses the SAME value on purpose: evals must test exactly what production runs.
# Only models that accept it are listed. A model that thinks first (Claude Haiku/Sonnet 5.5 think by
# default) refuses a changed temperature, so it gets none: the provider's default.
ZERO_TEMPERATURE_MODELS: frozenset[str] = frozenset(
    {
        # Accepted only with reasoning off; openai_api.py always sends reasoning_effort "none".
        # Checked 2026-12-14: developers.openai.com/api/docs/models/gpt-6-luna (effort "none"),
        # docs.litellm.ai/blog/gpt_6_sol_luna (temperature applies only when reasoning is off).
        "gpt-6-luna",
    }
)


def temperature_for(model_id: str) -> float | None:
    """0.0 for a model that accepts it, else None (send no temperature: the provider's default)."""
    return 0.0 if model_id in ZERO_TEMPERATURE_MODELS else None


@dataclass(frozen=True)
class Turn:
    """One Message as the AI sees it: from the Customer, or from the Business side
    (the Agent, a team member, or the system)."""

    role: Literal["customer", "business"]
    text: str


# ---------------------------------------------------------------- tools (story 6.4, AD-8)
# A "tool" is a function the AI may ASK us to run: it answers with a tool call (a name and
# arguments) instead of text. We run it and send the result back in the next call. The AI never
# runs code itself; it only asks. Each adapter turns these shapes into its provider's own
# request format, so every tool is defined ONCE (agent/tools.py).


@dataclass(frozen=True)
class ToolSpec:
    """One tool the AI may call: its name, what it does, and its arguments as a JSON Schema
    (a standard JSON description of an object's fields and their types)."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    """The AI asks to run one tool. call_id links our result back to this call.

    replay is the adapter's own copy of the AI's answer (Claude: its content blocks, thinking
    included). Some providers need that answer sent back unchanged with the result. Only the
    adapter that made it reads it, and it never goes to traces (it may hold the AI's thinking)."""

    call_id: str
    name: str
    arguments: dict[str, Any]
    replay: Any = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class ToolStep:
    """One tool call of this turn, and what our code answered. is_error tells the AI that the
    tool could not run (an unknown tool, bad arguments)."""

    call: ToolCall
    result: str
    is_error: bool = False


@dataclass(frozen=True)
class AIReply:
    """The AI's answer and what it cost in tokens (story 6.3). The port carries the counts, so
    every caller can trace the cost the same way, whatever the provider calls these fields.

    Either tool_call is set (the AI asks for a tool; text may be ""), or text is not blank."""

    text: str
    input_tokens: int
    output_tokens: int
    tool_call: ToolCall | None = None


class AIModel(Protocol):
    model_id: str
    # The most tokens one call may write (AI_MAX_TOKENS). metered.py reserves money for it.
    max_output_tokens: int
    # The temperature every call sends (temperature_for); None = the provider's default.
    # The eval result records it (Story 7.2).
    temperature: float | None

    def reply(
        self,
        system: str,
        turns: list[Turn],
        timeout_seconds: float,
        tools: Sequence[ToolSpec] = (),
        steps: Sequence[ToolStep] = (),
        may_call_tools: bool = True,
    ) -> AIReply:
        """The AI's answer, within timeout_seconds. Raises AIFailed on any provider error,
        timeout, refusal, cut-off, or blank text.

        tools: what the AI may call. steps: this turn's earlier tool calls and results, in order
        (non-empty steps need non-empty tools: providers want the definitions then).
        may_call_tools=False: the AI must answer with text; a tool call then raises
        AIFailed("tool call not allowed")."""
        ...


class AIFailed(RuntimeError):
    """The AI gave no usable answer: an error, a timeout, a refusal, or blank text.

    str(error) is a short reason only, never provider text (AD-13). The token counts are kept
    when the provider answered: a refused or cut-off reply is still billed (story 6.3).

    bill_unknown: the call may have reached the provider, but we got no token counts (a timeout or
    a dropped connection). The provider may still bill it, so the wallet keeps the whole reserve
    (story 6.10: count too much, never too little)."""

    def __init__(self, reason: str, input_tokens: int = 0, output_tokens: int = 0, *, bill_unknown: bool = False):
        super().__init__(reason)
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.bill_unknown = bill_unknown


class AIConfigError(RuntimeError):
    """The AI env vars are missing or not allowed here (e.g. Groq outside local/dev)."""


def as_chat(turns: list[Turn]) -> list[Turn]:
    """The turns in the shape chat APIs accept: the first turn is the Customer's, and the
    roles take turns. Leading Business turns are dropped; neighbours with the same role are
    joined into one turn (two Customer Messages in a row become one, one per line)."""
    chat: list[Turn] = []
    for turn in turns:
        if not chat and turn.role == "business":
            continue
        if chat and chat[-1].role == turn.role:
            chat[-1] = Turn(turn.role, f"{chat[-1].text}\n{turn.text}")
        else:
            chat.append(turn)
    return chat


# Our side names -> the chat API's role names. Claude and Groq use the same two names.
_CHAT_ROLES = {"customer": "user", "business": "assistant"}


def as_chat_messages(turns: list[Turn]) -> list[dict[str, str]]:
    """The turns as chat API messages: [{"role": "user" | "assistant", "content": ...}]."""
    return [{"role": _CHAT_ROLES[turn.role], "content": turn.text} for turn in as_chat(turns)]


# Providers that send a bill. Each needs its model in pricing.py.
PAID_PROVIDERS = frozenset({"claude", "openai"})


@lru_cache
def get_ai() -> AIModel:
    """The one AI adapter for this process, chosen by env vars. Cached; tests call
    get_ai.cache_clear(). Imports are inside, so a process only loads the SDK it uses."""
    settings = get_settings()
    if settings.ai_provider is None or settings.ai_model is None:
        raise AIConfigError("Set AI_PROVIDER (claude | openai | groq | fake) and AI_MODEL.")
    # A paid model with no price would cost $0 in the monthly wallet: the budget could never stop it
    # (story 6.10, NFR-7). So it refuses to start (fail closed). Groq's free tier and the fake AI need none.
    if settings.ai_provider in PAID_PROVIDERS and not has_price(settings.ai_model):
        raise AIConfigError("AI_MODEL has no price in agent/pricing.py. A paid model needs one (NFR-7).")
    if settings.ai_provider == "claude":
        from app.modules.agent.adapters.claude import ClaudeAI

        return ClaudeAI(settings.ai_model)
    if settings.ai_provider == "openai":
        from app.modules.agent.adapters.openai_api import OpenAIAI

        return OpenAIAI(settings.ai_model)
    if settings.ai_provider == "groq":
        from app.modules.agent.adapters.groq import GroqAI

        return GroqAI(settings.ai_model)
    from app.modules.agent.adapters.fake import FakeAI

    return FakeAI()
