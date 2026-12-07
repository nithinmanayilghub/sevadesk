# AD-13 (story 6.3): Message text goes to Langfuse only, masked. The app's global provider,
# which sends spans to Grafana Tempo, never gets the generation span or its text.
import uuid

from opentelemetry import trace
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.modules.agent import llm_trace


def test_message_text_never_reaches_tempo(chat, spans, monkeypatch):
    exporter = InMemorySpanExporter()
    langfuse = llm_trace.make_langfuse(f"pk-test-{uuid.uuid4()}", "sk-test", span_exporter=exporter)
    monkeypatch.setattr(llm_trace, "get_langfuse", lambda: langfuse)
    chat.send("call me on 98765 43210")
    spans.clear()

    # The worker runs the job inside a span of the global provider; do the same here.
    with trace.get_tracer("test").start_as_current_span("job") as job:
        chat.answer(1)
    langfuse.flush()

    # Langfuse got the generation, in the job's trace, with the phone number masked.
    (generation,) = [s for s in exporter.get_finished_spans() if s.name == "agent_reply"]
    assert generation.context.trace_id == job.get_span_context().trace_id
    assert "98765 43210" not in str(dict(generation.attributes))
    # Tempo's side has no Langfuse span and no Langfuse attribute.
    tempo = spans.finished()
    assert tempo, "the job span should be recorded"
    assert all(span.name != "agent_reply" for span in tempo)
    assert not [key for span in tempo for key in span.attributes if key.startswith("langfuse.")]
    langfuse.shutdown()
