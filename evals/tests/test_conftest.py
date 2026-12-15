# Tests for the eval marker hooks in evals/tests/conftest.py (Story 7.4).
import importlib.util
from types import SimpleNamespace

import pytest

from evals.tests import conftest


def test_judge_run_without_deepeval_is_a_usage_error(monkeypatch):
    # Regression (final review): `pytest -m eval` without deepeval showed "1 skipped" and exited green,
    # so an old results/judge.json looked like a fresh run. Now it stops with a clear message.
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    config = SimpleNamespace(option=SimpleNamespace(markexpr="eval"))
    with pytest.raises(pytest.UsageError, match="--with deepeval"):
        conftest.pytest_collection_modifyitems(config, [])
