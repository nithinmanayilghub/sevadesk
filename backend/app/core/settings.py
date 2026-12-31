# Settings: reads the app's configuration from environment variables.
from functools import lru_cache
from typing import Literal

from pydantic import PositiveFloat, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Env vars are matched by field name, ignoring case: DATABASE_URL, APP_VERSION.
    # No .env file is read: docker compose passes the env vars in.
    model_config = SettingsConfigDict(extra="ignore")

    database_url: str  # required: app will not start without it
    redis_url: str  # required: Valkey/Redis address, e.g. redis://host:6379/0
    app_version: str = "dev"
    # Where this runs: local | dev | staging | demo. Unset counts as "not local/dev" (fail closed).
    app_env: str | None = None
    # How many proxies stand in front of the backend (story 8.5). Each one appends an IP to
    # X-Forwarded-For. 1 = Caddy (local, demo). 2 = CloudFront + ALB (AWS). core/client_ip.py.
    trusted_proxy_hops: PositiveInt = 1
    # The AI (story 6.1, AD-11): which adapter and the exact model id (AR-24). The worker
    # needs them and checks them at start (agent.ai.get_ai). The API uses them for the Owner
    # Assistant (story 10.1); without them only that page says "try again later".
    ai_provider: Literal["claude", "openai", "groq", "fake"] | None = None
    ai_model: str | None = None
    # OpenAI key: the demo's AI. Groq key: local/dev only. SecretStr: never shown in a log or an
    # error text.
    openai_api_key: SecretStr | None = None
    # (Claude's key, ANTHROPIC_API_KEY, is read by the anthropic SDK itself.)
    groq_api_key: SecretStr | None = None
    # Langfuse records each AI call (story 6.3). Off unless BOTH keys are set (a missing or blank key = off);
    # replies still work. The worker and the API (story 10.1) use these.
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str | None = None  # None = Langfuse Cloud's default address
    # Most AI calls one Business may make per UTC day (story 6.3, NFR-7: 200 on demo).
    agent_daily_cap: PositiveInt = 200
    # Most USD the AI may cost in one UTC month, for ALL Businesses together (story 6.10, NFR-7).
    # Over it, every chat goes to a person. Keep the OpenAI project budget at the same amount.
    agent_monthly_budget_usd: PositiveFloat = 3.0


@lru_cache
def get_settings() -> Settings:
    # Cached so we build Settings once. Tests call get_settings.cache_clear().
    return Settings()
