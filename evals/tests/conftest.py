# Shared fixtures for the eval tests. `world` starts the eval database ONCE per test run (Postgres
# and Valkey in Docker, migrated and seeded): starting containers is slow. Only tests that ask for
# it start it, so the pure tests still run without Docker.
import pytest

from evals.eval_world import eval_world


@pytest.fixture(scope="session")
def world():
    with eval_world() as seeded:
        yield seeded
