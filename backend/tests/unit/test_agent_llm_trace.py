# Unit tests for llm_trace (story 6.3, AR-11, AD-13): each AI call becomes one Langfuse
# "generation" with model, prompt version, tokens, cost; its text is masked; nothing breaks
# when Langfuse is off. Spans go to an in-memory exporter: no network.
import json
import logging
import uuid

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.modules.agent.ai import AIFailed, AIReply, ToolCall, ToolStep, Turn
from app.modules.agent.llm_trace import make_langfuse, traced_reply

T = 5.0
PHONE_TEXT = "call me on 98765 43210"


class StubAI:
    """Answers with a fixed AIReply, or raises the given error."""

    def __init__(self, reply=None, error=None, model_id="claude-haiku-5-5"):
        self.result, self.error, self.model_id = reply, error, model_id

    def reply(self, system, turns, timeout_seconds, **_):
        if self.error is not None:
            raise self.error
        return self.result


@pytest.fixture
def traced():
    """A Langfuse client that exports to memory. Langfuse keeps ONE shared client per public
    key, so each test gets its own key; otherwise it would get an earlier test's exporter."""
    exporter = InMemorySpanExporter()
    langfuse = make_langfuse(public_key=f"pk-test-{uuid.uuid4()}", secret_key="sk-test", span_exporter=exporter)

    def call(ai, turns=None, **tool_args):
        try:
            turns_ = turns or [Turn("customer", "hi")]
            return traced_reply(ai, "reply.v1", "You are the assistant.", turns_, T, langfuse, **tool_args)
        finally:
            langfuse.flush()

    call.exporter = exporter
    yield call
    langfuse.shutdown()


def generation(exporter):
    spans = exporter.get_finished_spans()
    (span,) = [s for s in spans if s.attributes.get("langfuse.observation.type") == "generation"]
    return span


def all_text(span) -> str:
    """Every value the span carries: attributes, events, and status."""
    parts = [str(v) for v in span.attributes.values()]
    parts += [f"{event.name} {dict(event.attributes or {})}" for event in span.events]
    parts.append(str(span.status.description))
    return " ".join(parts)


def test_generation_records_model_version_usage_cost(traced):
    assert traced(StubAI(AIReply("hi", 1000, 200))) == AIReply("hi", 1000, 200)
    attrs = generation(traced.exporter).attributes
    assert attrs["langfuse.observation.model.name"] == "claude-haiku-5-5"
    assert attrs["langfuse.version"] == "reply.v1"
    assert json.loads(attrs["langfuse.observation.usage_details"]) == {"input": 1000, "output": 200}
    # Haiku 5.5: 1000 x 0.10 / 1M + 200 x 0.50 / 1M = 0.0001 + 0.0001
    assert json.loads(attrs["langfuse.observation.cost_details"])["total"] == pytest.approx(0.0002)


def test_generation_input_is_masked(traced):
    traced(StubAI(AIReply("ok", 1, 1)), [Turn("customer", PHONE_TEXT)])
    span = generation(traced.exporter)
    assert "98765 43210" not in all_text(span)
    assert "[PHONE]" in span.attributes["langfuse.observation.input"]


def test_generation_joins_the_current_trace(traced):
    # The job's span lives in another provider (Grafana's); the generation still joins its trace.
    parent_tracer = TracerProvider().get_tracer("test")
    with parent_tracer.start_as_current_span("job") as parent:
        traced(StubAI(AIReply("ok", 1, 1)))
    assert generation(traced.exporter).context.trace_id == parent.get_span_context().trace_id


def test_failed_call_is_recorded_as_error(traced):
    # The provider's own text may quote the Customer: it must not reach any span part.
    error = AIFailed("timeout", 50, 0)
    error.__cause__ = RuntimeError(f"Customer said {PHONE_TEXT}")
    with pytest.raises(AIFailed):
        traced(StubAI(error=error))
    span = generation(traced.exporter)
    assert span.attributes["langfuse.observation.level"] == "ERROR"
    assert json.loads(span.attributes["langfuse.observation.usage_details"]) == {"input": 50, "output": 0}
    assert "Customer said" not in all_text(span)
    assert "98765 43210" not in all_text(span)


@pytest.mark.parametrize("public_key", [None, ""], ids=["no_key", "blank_key"])
def test_traced_reply_works_with_langfuse_off(monkeypatch, public_key):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    exporter = InMemorySpanExporter()
    langfuse = make_langfuse(public_key=public_key, secret_key=None, span_exporter=exporter)
    reply = traced_reply(StubAI(AIReply("ok", 1, 1)), "reply.v1", "system", [Turn("customer", "hi")], T, langfuse)
    langfuse.flush()
    assert reply == AIReply("ok", 1, 1)
    assert exporter.get_finished_spans() == ()


@pytest.mark.parametrize(
    ("ai", "outcome"),
    [(StubAI(AIReply("ok", 3, 2)), "ok"), (StubAI(error=AIFailed("refusal", 3, 2)), "failed")],
)
def test_logs_cost_without_text(traced, caplog, ai, outcome):
    # Loki keeps this line; the daily cost alert sums cost_usd. Never the Message text (AD-13).
    with caplog.at_level(logging.INFO, logger="app.modules.agent.llm_trace"):
        try:
            traced(ai, [Turn("customer", PHONE_TEXT)])
        except AIFailed:
            pass
    (record,) = [r for r in caplog.records if r.getMessage() == "ai call finished"]
    assert (record.model, record.prompt_version, record.outcome) == ("claude-haiku-5-5", "reply.v1", outcome)
    assert (record.input_tokens, record.output_tokens) == (3, 2)
    assert record.cost_usd == pytest.approx(3 * 0.10 / 1e6 + 2 * 0.50 / 1e6)
    assert record.latency_ms >= 0
    # The whole phone: "98765" alone also matches a random thread id in the record.
    assert all("98765 43210" not in str(vars(r)) for r in caplog.records)


def test_blank_secret_key_means_off(monkeypatch):
    # Story 6.3 review #7: a public key alone is not enough; both keys must be set.
    # setenv to "", not delenv: local compose passes "" for an unset variable.
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "")
    exporter = InMemorySpanExporter()
    langfuse = make_langfuse(public_key=f"pk-test-{uuid.uuid4()}", secret_key="", span_exporter=exporter)
    reply = traced_reply(StubAI(AIReply("ok", 1, 1)), "reply.v1", "system", [Turn("customer", "hi")], T, langfuse)
    langfuse.flush()
    assert reply == AIReply("ok", 1, 1)
    assert exporter.get_finished_spans() == ()


def test_blank_reply_is_recorded_as_error_with_tokens(traced):
    # Review (mattpocock): a blank reply used to be refused AFTER tracing, so Langfuse showed
    # "ok" and the bill was lost. It is a failure, and the provider still billed it.
    with pytest.raises(AIFailed, match="blank reply") as raised:
        traced(StubAI(AIReply("   ", 7, 4)))
    assert (raised.value.input_tokens, raised.value.output_tokens) == (7, 4)
    span = generation(traced.exporter)
    assert span.attributes["langfuse.observation.level"] == "ERROR"
    assert json.loads(span.attributes["langfuse.observation.usage_details"]) == {"input": 7, "output": 4}


# ---------------------------------------------------------------- tools (story 6.4, AD-13)
SAVE = ToolCall(
    "c1", "save_booking_details", {"address": "Flat 4, MG Road", "phone": "9876543210", "problem": "AC leaks"}
)


def test_tool_arguments_named_address_and_phone_are_masked(traced):
    # The arguments stay a dict in the trace, so mask() hides keys named like address/phone.
    traced(StubAI(AIReply("Thanks!", 1, 1)), steps=[ToolStep(SAVE, '{"saved": ["address"]}')])
    text = all_text(generation(traced.exporter))
    assert "MG Road" not in text
    assert "9876543210" not in text
    assert "AC leaks" in text  # the problem text is not personal data (NFR-8)
    assert "save_booking_details" in text


def test_tool_call_output_is_recorded(traced):
    traced(StubAI(AIReply("", 1, 1, tool_call=SAVE)))
    output = generation(traced.exporter).attributes["langfuse.observation.output"]
    assert "save_booking_details" in output
    assert "MG Road" not in output


def test_tool_call_with_no_text_is_not_a_blank_reply(traced):
    assert traced(StubAI(AIReply("", 1, 1, tool_call=SAVE))).tool_call == SAVE
