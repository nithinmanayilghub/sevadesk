import pytest
from pydantic import ValidationError

from app.core.settings import Settings


def test_settings_read_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@h:5432/d")
    monkeypatch.setenv("REDIS_URL", "redis://h:6379/0")
    monkeypatch.setenv("APP_VERSION", "1.2.3")
    s = Settings()
    assert s.database_url == "postgresql+psycopg://u:p@h:5432/d"
    assert s.redis_url == "redis://h:6379/0"
    assert s.app_version == "1.2.3"


def test_settings_default_version(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@h:5432/d")
    monkeypatch.setenv("REDIS_URL", "redis://h:6379/0")
    monkeypatch.delenv("APP_VERSION", raising=False)
    assert Settings().app_version == "dev"


def test_settings_require_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings()


def test_settings_require_redis_url(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@h:5432/d")
    monkeypatch.delenv("REDIS_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings()


# ---------------------------------------------------------------- the monthly AI budget (story 6.10)


def _env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@h:5432/d")
    monkeypatch.setenv("REDIS_URL", "redis://h:6379/0")


def test_monthly_budget_defaults_to_3_usd(monkeypatch):
    _env(monkeypatch)
    monkeypatch.delenv("AGENT_MONTHLY_BUDGET_USD", raising=False)
    assert Settings().agent_monthly_budget_usd == 3.0


@pytest.mark.parametrize("value", ["0", "-1"])
def test_monthly_budget_must_be_positive(monkeypatch, value):
    # A zero or negative budget is a typo, not a plan: refuse to start.
    _env(monkeypatch)
    monkeypatch.setenv("AGENT_MONTHLY_BUDGET_USD", value)
    with pytest.raises(ValidationError):
        Settings()


def test_budget_in_micro_dollars_rounds(monkeypatch):
    # int(2.01 * 1_000_000) is 2_009_999: one micro-dollar short. round() gets it right.
    from app.core.settings import get_settings
    from app.modules.agent import cap

    _env(monkeypatch)
    monkeypatch.setenv("AGENT_MONTHLY_BUDGET_USD", "2.01")
    get_settings.cache_clear()
    try:
        assert cap.budget_micro_usd() == 2_010_000
    finally:
        get_settings.cache_clear()
