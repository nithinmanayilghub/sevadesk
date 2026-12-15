# Shared fixtures for the eval tests. `world` starts the eval database ONCE per test run (Postgres
# and Valkey in Docker, migrated and seeded): starting containers is slow. Only tests that ask for
# it start it, so the pure tests still run without Docker.
import pytest

from evals.eval_world import eval_world


@pytest.fixture(scope="session")
def world():
    with eval_world() as seeded:
        yield seeded


# The "eval" marker (Story 7.4): the local judge run. It plays every case on the real AI and pays for
# the judge, so it never runs by accident (CI runs `pytest evals/tests` with no -m). Only the exact
# command `pytest -m eval` runs it; `-m "not eval"` or no -m skips it.
def pytest_configure(config):
    config.addinivalue_line("markers", "eval: local-only DeepEval judge run (needs Docker, AI env vars, deepeval)")


def pytest_collection_modifyitems(config, items):
    if config.option.markexpr.strip() == "eval":
        return
    skip = pytest.mark.skip(reason="local judge run only: pytest -m eval")
    for item in items:
        if item.get_closest_marker("eval"):
            item.add_marker(skip)
