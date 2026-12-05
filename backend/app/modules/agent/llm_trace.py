# Every AI call is traced (story 6.3, AR-11, AD-13). traced_reply wraps ONE AI call:
#   1. Langfuse records it as a "generation": model, prompt version, input, output, tokens,
#      cost, and time taken. Input and output pass through core.masking.mask first.
#   2. One "ai call finished" log line, with numbers only (no text). Loki keeps it, and the
#      daily cost alert in Grafana adds up its cost_usd.
#
# Why Langfuse has its OWN TracerProvider (the object that makes and sends spans):
# the generation span holds the Message text. The app's global provider sends spans to
# Grafana Tempo, which must never hold Message text (AD-13). With its own provider, the span
# goes to Langfuse only. It still joins the job's trace: a new span takes its parent from the
# current OpenTelemetry context, which is shared by all providers. Same trace id, two tools.
#
# This is the only file that imports langfuse (a unit test checks this).
import logging
import time
from collections.abc import Sequence
from functools import lru_cache

from langfuse import Langfuse
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SpanExporter

from app.core.masking import mask
from app.core.settings import get_settings
from app.modules.agent.ai import AIFailed, AIModel, AIReply, ToolSpec, ToolStep, Turn
from app.modules.agent.pricing import cost_usd

logger = logging.getLogger(__name__)


def _mask(*, data: object, **_: object) -> object:
    # Langfuse calls this with data=... for every input, output, and metadata value.
    return mask(data)


def make_langfuse(
    public_key: str | None,
    secret_key: str | None,
    base_url: str | None = None,
    span_exporter: SpanExporter | None = None,
) -> Langfuse:
    """A Langfuse client with its own TracerProvider (see the top of this file).
    span_exporter: tests pass an in-memory one; None = send to Langfuse over the network."""
    provider = TracerProvider(resource=Resource.create({"service.name": "sevadesk-worker"}))
    return Langfuse(
        public_key=public_key or None,
        secret_key=secret_key or None,
        base_url=base_url or None,
        # Off unless BOTH keys are set: compose passes "" for an unset variable, and
        # Langfuse would start with empty credentials and fail every send (a 401).
        tracing_enabled=bool(public_key and secret_key),
        mask=_mask,
        tracer_provider=provider,
        span_exporter=span_exporter,
    )


@lru_cache
def get_langfuse() -> Langfuse:
    """The one Langfuse client for this process, from Settings. Tests call cache_clear()."""
    settings = get_settings()
    secret = settings.langfuse_secret_key.get_secret_value() if settings.langfuse_secret_key else None
    return make_langfuse(settings.langfuse_public_key, secret, settings.langfuse_base_url)


def traced_reply(
    ai: AIModel,
    prompt_version: str,
    system: str,
    turns: list[Turn],
    timeout_seconds: float,
    langfuse: Langfuse | None = None,
    *,
    tools: Sequence[ToolSpec] = (),
    steps: Sequence[ToolStep] = (),
    may_call_tools: bool = True,
) -> AIReply:
    """ai.reply(...), recorded in Langfuse and in one log line. Raises AIFailed like ai.reply.
    Tracing itself never stops a reply: with Langfuse off, the calls below do nothing.

    Tool arguments go into the trace as DICTS, never as JSON text (story 6.4): mask() then sees
    each key, and hides the whole value of keys named like "address" or "phone". (The name stays
    visible; NFR-8 allows it.) The adapter's replay copy never goes to the trace."""
    langfuse = langfuse or get_langfuse()
    started = time.monotonic()
    result: AIReply | None = None
    failure: AIFailed | None = None
    with langfuse.start_as_current_observation(
        as_type="generation",
        name="agent_reply",
        model=ai.model_id,
        version=prompt_version,
        input={
            "system": system,
            "turns": [{"role": t.role, "text": t.text} for t in turns],
            "steps": [{"tool": s.call.name, "arguments": s.call.arguments, "result": s.result} for s in steps],
        },
    ) as generation:
        try:
            result = ai.reply(
                system, turns, timeout_seconds=timeout_seconds, tools=tools, steps=steps, may_call_tools=may_call_tools
            )
            tokens = (result.input_tokens, result.output_tokens)
            # Adapters already refuse blank text; this guards any AI that does not. Raised here,
            # INSIDE the block, so the except below records it as an ERROR that keeps its bill.
            # A tool call may come with no text (story 6.4).
            if result.tool_call is None and not result.text.strip():
                raise AIFailed("blank reply", *tokens)
            output = (
                result.text
                if result.tool_call is None
                else {"tool_call": result.tool_call.name, "arguments": result.tool_call.arguments}
            )
            generation.update(output=output, **_usage(ai.model_id, *tokens))
        except AIFailed as error:
            # Caught INSIDE the block on purpose. If the error left the block, OpenTelemetry would
            # store it as a span event with its full chain: the provider's own text, which can
            # quote the Customer and which mask does not cover. We keep the short reason only.
            failure = error
            tokens = (error.input_tokens, error.output_tokens)
            generation.update(level="ERROR", status_message=str(error), **_usage(ai.model_id, *tokens))

    # Logged AFTER the block, so the line's trace and span ids point at the job's span (which is
    # in Tempo), not at the generation span (which is only in Langfuse).
    logger.info(
        "ai call finished",
        extra={
            "model": ai.model_id,
            "prompt_version": prompt_version,
            "input_tokens": tokens[0],
            "output_tokens": tokens[1],
            "cost_usd": cost_usd(ai.model_id, *tokens),
            "latency_ms": round((time.monotonic() - started) * 1000),
            "outcome": "failed" if failure else "ok",
            # The tool's NAME only, never its arguments (AD-13).
            "tool_call": result.tool_call.name if result is not None and result.tool_call else None,
        },
    )
    if failure is not None:
        raise failure
    assert result is not None
    return result


def _usage(model_id: str, input_tokens: int, output_tokens: int) -> dict:
    return {
        "usage_details": {"input": input_tokens, "output": output_tokens},
        "cost_details": {"total": cost_usd(model_id, input_tokens, output_tokens)},
    }
