# Fixtures for every test (unit and integration).
import pytest

from app.modules.agent.llm_trace import get_langfuse


@pytest.fixture(autouse=True)
def langfuse_off(monkeypatch):
    """Story 6.3: tests never send data to Langfuse Cloud, even when a developer's shell has
    LANGFUSE_* keys set. A test that needs Langfuse builds its own client with an in-memory
    exporter (see test_agent_llm_trace.py)."""
    for name in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    get_langfuse.cache_clear()
    yield
    get_langfuse.cache_clear()
