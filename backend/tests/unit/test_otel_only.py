# Guard: app code uses only OpenTelemetry for observability, so the tool changes by config alone.
import ast
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2] / "app"

# Third-party packages the app may import. Observability goes through "opentelemetry" only.
ALLOWED = {
    "fastapi",
    "pydantic",
    "pydantic_core",  # part of pydantic: custom validation messages
    "pydantic_settings",
    "pwdlib",  # Argon2id password hashing (AD-5)
    "sqlalchemy",
    "alembic",
    "redis",
    "saq",
    "starlette",
    "opentelemetry",
    # Langfuse records each AI call (story 6.3): allowed ONLY in agent/llm_trace.py. That narrower
    # rule is test_only_llm_trace_imports_langfuse below.
    "langfuse",
    # AI provider SDKs (story 6.1): allowed ONLY in agent/adapters/. That narrower rule is
    # test_agent_ai.py::test_only_adapters_import_provider_sdks.
    "anthropic",
    "openai",
}


def disallowed_imports(source: str) -> set[str]:
    """Top-level packages imported by source that are not stdlib, not our app, and not allowed."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        for name in names:
            top = name.split(".")[0]
            if top not in sys.stdlib_module_names and top != "app" and top not in ALLOWED:
                found.add(top)
    return found


def test_detector_flags_a_vendor_sdk():
    assert disallowed_imports("import sentry_sdk\nfrom opentelemetry import trace") == {"sentry_sdk"}


def test_only_llm_trace_imports_langfuse():
    # Story 6.3: Langfuse is the ONE vendor SDK for observability, allowed in one file only.
    # Everything else still goes through OpenTelemetry.
    users = sorted(
        str(path.relative_to(APP_DIR)).replace("\\", "/") for path in APP_DIR.rglob("*.py") if _imports_langfuse(path)
    )
    assert users == ["modules/agent/llm_trace.py"]


def _imports_langfuse(path: Path) -> bool:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        if any(name.split(".")[0] == "langfuse" for name in names):
            return True
    return False


def test_app_uses_only_opentelemetry_for_observability():
    files = list(APP_DIR.rglob("*.py"))
    assert files
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert disallowed_imports(text) == set(), path
        assert "grafana.net" not in text, path
