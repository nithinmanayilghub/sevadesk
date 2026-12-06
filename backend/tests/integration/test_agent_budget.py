# The monthly AI wallet (story 6.10, NFR-7, AR-17): one global Redis counter of micro-dollars per
# UTC month. Each AI call RESERVES its worst-case cost first, then SETTLES (corrects) the counter
# with the real cost. At 80 % one warning line; over 100 % no call.
import logging
import threading

import pytest

from app.core.redis_client import get_redis
from app.core.settings import get_settings
from app.modules.agent import cap

MONTH = "2026-12"


@pytest.fixture
def budget_of_1000(migrated_db, monkeypatch):
    """A tiny budget: $0.001 = 1000 micro-dollars, so a test fills it in a few calls."""
    monkeypatch.setattr(get_settings(), "agent_monthly_budget_usd", 0.001)


def spent(month: str = MONTH) -> int:
    return int(get_redis().get(cap.budget_key(month)) or 0)


def warnings(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == "agent budget warning"]


def test_budget_key_shape():
    # No business_id: the wallet is global (AD-3 exception).
    assert cap.budget_key("2026-12") == "spend:global:2026-12"


def test_reserve_allows_up_to_the_budget_then_refuses(budget_of_1000):
    assert [cap.reserve_spend(400, MONTH) for _ in range(3)] == [True, True, False]
    assert spent() == 800  # the refused call's reserve was given back


def test_exactly_the_budget_is_allowed(budget_of_1000):
    assert cap.reserve_spend(1000, MONTH) is True
    assert cap.reserve_spend(1, MONTH) is False


def test_a_full_wallet_refuses_a_free_call(budget_of_1000):
    # A free model reserves 0. Once the wallet is full, it must stop too ("100 % -> no call").
    cap.reserve_spend(1000, MONTH)
    assert cap.reserve_spend(0, MONTH) is False


def test_settle_corrects_the_counter(budget_of_1000):
    cap.reserve_spend(400, MONTH)
    cap.settle_spend(-250, MONTH)  # the call really cost 150
    assert spent() == 150


def test_reserves_race_safely(budget_of_1000):
    # Ten jobs at once: INCRBY is atomic, so only two 400s fit in 1000. Never more spend.
    results: list[bool] = []
    threads = [threading.Thread(target=lambda: results.append(cap.reserve_spend(400, MONTH))) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [False] * 8 + [True] * 2
    assert spent() == 800


def test_warning_logs_once_per_month(budget_of_1000, caplog):
    with caplog.at_level(logging.WARNING):
        cap.reserve_spend(500, MONTH)  # 50 %: quiet
        assert warnings(caplog) == []
        cap.reserve_spend(300, MONTH)  # 80 %: one line
        cap.reserve_spend(100, MONTH)  # 90 %: no second line
        assert len(warnings(caplog)) == 1
        assert (warnings(caplog)[0].spent_micro_usd, warnings(caplog)[0].budget_micro_usd) == (800, 1000)
        cap.reserve_spend(900, "2027-01")  # a new month warns again
        assert len(warnings(caplog)) == 2


def test_new_month_starts_at_zero(budget_of_1000):
    cap.reserve_spend(1000, MONTH)
    assert cap.reserve_spend(400, "2027-01") is True


def test_budget_key_gets_a_ttl(budget_of_1000):
    # Without an expiry, Redis would keep one key per month forever.
    cap.reserve_spend(400, MONTH)
    assert 0 < get_redis().ttl(cap.budget_key(MONTH)) <= cap.SPEND_TTL_SECONDS
    # Settle on a missing key (Redis was wiped mid-call) must not make a key that never expires.
    cap.settle_spend(-100, "2027-02")
    assert 0 < get_redis().ttl(cap.budget_key("2027-02")) <= cap.SPEND_TTL_SECONDS
