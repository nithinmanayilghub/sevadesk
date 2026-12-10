# Unit tests for the expiry jobs in worker.py (Story 6.9, AR-6, AR-22).
# The cron lists the Businesses with overdue requests, then enqueues ONE job per Business.
# No database and no queue here: the two calls into bookings/expiry.py and enqueue are faked.
import asyncio
import uuid

import pytest

from app.core.settings import get_settings

A = uuid.uuid7()
B = uuid.uuid7()


@pytest.fixture
def worker(monkeypatch):
    # worker.py builds its queue on import, so it needs these env vars (no connection is made).
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused/unused")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    get_settings.cache_clear()
    from app import worker

    return worker


def test_sweep_cron_enqueues_one_job_per_business(worker, monkeypatch):
    # Behaviour: one expire_requests job per Business, keyed by the Business; a failed enqueue
    # for one Business does not stop the next one.
    monkeypatch.setattr(worker.expiry, "due_businesses", lambda now: [A, B])
    calls: list[tuple[str, dict]] = []

    async def fake_enqueue(job_name: str, **kwargs) -> bool:
        calls.append((job_name, kwargs))
        return kwargs["business_id"] != str(A)  # A's enqueue fails

    monkeypatch.setattr(worker, "enqueue", fake_enqueue)

    asyncio.run(worker.sweep_expired_requests({}))

    assert [name for name, _ in calls] == ["expire_requests", "expire_requests"]
    assert [kwargs["business_id"] for _, kwargs in calls] == [str(A), str(B)]
    assert [kwargs["key"] for _, kwargs in calls] == [f"expire_requests:{A}", f"expire_requests:{B}"]


def test_expire_job_runs_for_its_business(worker, monkeypatch):
    # Behaviour: the job expires the requests of the Business named in its payload, and no other.
    seen: list[uuid.UUID] = []

    def fake_expire(business_id: uuid.UUID) -> int:
        seen.append(business_id)
        return 2

    monkeypatch.setattr(worker.expiry, "expire_business", fake_expire)

    asyncio.run(worker.expire_requests({}, business_id=str(A)))

    assert seen == [A]
