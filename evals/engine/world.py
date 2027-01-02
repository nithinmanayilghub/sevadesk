# The eval world (Story 7.2, AR-18): a fresh, seeded test database for one eval run.
#
# It starts Postgres and Valkey in Docker (Testcontainers), migrates the database to the newest
# version, and seeds the two fake eval Businesses through the modules' public functions
# (app.modules.demo.seed, AD-2). The real agent loop then runs against it, exactly as in production.
#
# Settings are read from env vars and cached, so the world sets its env vars, clears the caches,
# and on exit puts everything back (and clears the caches again, so nothing points at the stopped
# containers).
import os
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.orm import Session
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.valkey import ValkeyContainer

from app.core.db import get_engine
from app.core.redis_client import get_redis
from app.core.settings import get_settings
from app.modules.agent.ai import get_ai
from app.modules.demo.seed import SeededBusiness, seed_business
from evals.engine.businesses import EVAL_BUSINESSES

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "backend" / "alembic.ini"
# The same images as the backend integration tests.
POSTGRES_IMAGE = "postgres:18"
VALKEY_IMAGE = "valkey/valkey:9.0"
# Fresh Valkey per run, so these limits count only this run. The monthly budget is the run's spend
# ceiling: a runaway run stops there (every chat goes to a person).
RUN_LIMITS = {"AGENT_DAILY_CAP": "10000", "AGENT_MONTHLY_BUDGET_USD": "1.0"}
# Eval traffic stays out of Langfuse (agent-architecture-v2 "Evals"). Settings read no .env file,
# so removing these really turns tracing off.
REMOVED_ENV = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")


@dataclass(frozen=True)
class World:
    """The seeded eval Businesses, by key ("solo", "team")."""

    businesses: dict[str, SeededBusiness]


def _clear_caches() -> None:
    for cached in (get_settings, get_engine, get_redis, get_ai):
        cached.cache_clear()


@contextmanager
def eval_world() -> Iterator[World]:
    with (
        PostgresContainer(POSTGRES_IMAGE, driver="psycopg") as postgres,
        ValkeyContainer(VALKEY_IMAGE) as valkey,
    ):
        changes = {
            "DATABASE_URL": postgres.get_connection_url(),
            # redis-py does not accept the valkey:// scheme, so build redis:// ourselves.
            "REDIS_URL": f"redis://{valkey.get_host()}:{valkey.get_exposed_port()}/0",
            **RUN_LIMITS,
        }
        saved = {name: os.environ.get(name) for name in (*changes, *REMOVED_ENV)}
        os.environ.update(changes)
        for name in REMOVED_ENV:
            os.environ.pop(name, None)
        _clear_caches()
        try:
            command.upgrade(Config(str(ALEMBIC_INI)), "head")
            yield World(businesses=_seed())
        finally:
            get_engine().dispose()
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            _clear_caches()


def _seed() -> dict[str, SeededBusiness]:
    # One transaction for both: a half-seeded world never runs. Nobody logs in to an eval Business,
    # so the password is random and thrown away.
    password = secrets.token_urlsafe(16)
    with Session(get_engine()) as session, session.begin():
        return {key: seed_business(session, spec, password) for key, spec in EVAL_BUSINESSES.items()}
