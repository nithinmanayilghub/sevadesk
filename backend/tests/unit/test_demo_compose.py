# Text checks on infra/demo/: the demo stack runs CI's images, keeps its data, and lets Neon sleep.
import re
from pathlib import Path

# backend/tests/unit/<this file> -> parents[3] is the repo root.
DEMO_DIR = Path(__file__).resolve().parents[3] / "infra" / "demo"
COMPOSE = DEMO_DIR / "docker-compose.yml"
E2E_COMPOSE = DEMO_DIR.parent / "compose" / "docker-compose.e2e.yml"
SECRET_KEYS = (
    "DEMO_DOMAIN",
    "DATABASE_URL",
    "OTLP_EXPORT_ENDPOINT",
    "OTLP_EXPORT_AUTH",
    # The demo AI (OpenAI, decision 2026-12-04) and Langfuse (story 6.3).
    "OPENAI_API_KEY",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
)


def _text() -> str:
    return COMPOSE.read_text(encoding="utf-8")


def _services_part() -> str:
    return _text().split("\nservices:\n", 1)[1].split("\nvolumes:\n", 1)[0]


def _services() -> set[str]:
    return set(re.findall(r"^  ([\w-]+):\n", _services_part(), re.M))


def _service_block(name: str) -> str:
    """Return the text of one service: from '  <name>:' to the next service (or end of section)."""
    match = re.search(rf"^  {name}:\n(.*?)(?=^  [\w-]+:\n|\Z)", _services_part(), re.S | re.M)
    assert match, f"service '{name}' not found in demo compose"
    return match.group(1)


def _anchor_block(name: str) -> str:
    """Return the text of a top-level block like 'x-backend: &backend'."""
    match = re.search(rf"^{name}:.*?\n(.*?)(?=^\S)", _text(), re.S | re.M)
    assert match, f"top-level block '{name}' not found in demo compose"
    return match.group(1)


# Behaviour: the demo never builds; it runs the exact images CI pushed for one commit.
def test_demo_runs_only_ghcr_images_by_tag():
    text = _text()
    assert "build:" not in text
    assert "ghcr.io/nithinmanayilghub/sevadesk-backend:${IMAGE_TAG:?" in text
    assert "ghcr.io/nithinmanayilghub/sevadesk-frontend:${IMAGE_TAG:?" in text


# Behaviour: Postgres is Neon, outside the VM, so there is no database container.
def test_demo_has_no_database_container():
    assert _services() == {"caddy", "frontend", "backend", "worker", "valkey", "otel-collector"}


# Behaviour: Valkey writes every change to disk (AOF), so queued jobs survive a restart.
def test_demo_valkey_keeps_jobs_across_restarts():
    block = _service_block("valkey")
    assert '"--appendonly", "yes"' in block
    assert "valkey_data:/data" in block


# Behaviour: Caddy keeps its TLS certificates on a volume, so a restart does not ask for new ones.
def test_demo_caddy_keeps_its_certificates():
    assert "caddy_data:/data" in _service_block("caddy")


# Behaviour: no healthcheck calls /api/health (it queries Postgres), so Neon can sleep (AR-22).
def test_demo_healthchecks_never_touch_the_database():
    assert "/api/health" not in _text()


# Behaviour: every container comes back after a crash or a VM reboot.
def test_every_demo_service_restarts_after_a_reboot():
    assert "restart: unless-stopped" in _anchor_block("x-backend")
    for name in _services():
        block = _service_block(name)
        assert "restart: unless-stopped" in block or "<<: *backend" in block, name


# Behaviour: only an example env file is in git, with every secret left empty.
def test_demo_secrets_are_not_committed():
    example = (DEMO_DIR / ".env.example").read_text(encoding="utf-8")
    for key in SECRET_KEYS:
        assert re.search(rf"^{key}=$", example, re.M), key
    assert not (DEMO_DIR / ".env").exists()


# Behaviour (stories 6.3, 10.1): the demo's Agent (worker) and Owner Assistant (API) run a real AI,
# with the same caps. Both get it from the shared block.
def test_demo_api_and_worker_run_openai():
    block = _anchor_block("x-backend")
    for name in ("backend", "worker"):
        service = _service_block(name)
        assert "<<: *backend" in service
        assert "environment:" not in service  # its own block would replace the shared one
    # Decision 2026-12-04: the demo runs OpenAI (paid; does not train on API data).
    assert "AI_PROVIDER: openai" in block
    # Regression: Groq retired llama-3.3-70b-versatile on 2026-08-16 and every demo call failed
    # with NotFoundError (404). gpt-6-luna has no announced shutdown (checked 2026-12-04).
    assert "AI_MODEL: gpt-6-luna" in block
    assert "GROQ" not in block
    assert "llama-3.3-70b-versatile" not in _text()
    assert "AGENT_DAILY_CAP: 200" in block  # NFR-7
    assert "AGENT_MONTHLY_BUDGET_USD: 3" in block  # NFR-7, story 6.10
    assert "until story 6.3" not in _text()


# Behaviour (story 6.3): without its AI and Langfuse keys the demo refuses to start, instead of
# failing on every Customer Message ("${VAR:?...}" stops docker compose with a message).
def test_demo_needs_its_ai_keys():
    block = _anchor_block("x-backend")
    for key in ("OPENAI_API_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        assert f"{key}: ${{{key}:?" in block, key


# Behaviour (story 6.3): the backend knows it is the demo too, so the Chat Page can warn visitors.
def test_demo_backend_and_worker_know_they_are_the_demo():
    assert "APP_ENV: demo" in _anchor_block("x-backend")


# Behaviour (story 10.1): the E2E stack never uses a paid AI, also when a local .env has real keys.
def test_e2e_backend_and_worker_never_use_a_paid_ai():
    text = E2E_COMPOSE.read_text(encoding="utf-8")
    shared = text.split("x-fake-ai: &fake_ai\n", 1)[1].split("\nservices:\n", 1)[0]
    assert "AI_PROVIDER: fake" in shared
    for key in ("GROQ_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        assert f'{key}: ""' in shared, key
    for name in ("backend", "worker"):
        assert re.search(rf"^  {name}:\n    environment: \*fake_ai$", text, re.M), name
