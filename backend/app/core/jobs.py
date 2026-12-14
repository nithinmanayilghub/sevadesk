# Jobs: names, and the one helper that sends a job to the worker queue (AD-7, AD-15).
# Every job carries "traceparent" and "request_id", so the worker joins the same trace.
import logging
from functools import lru_cache

from opentelemetry import propagate
from saq import Queue

from app.core.settings import get_settings
from app.core.telemetry import request_id_var

logger = logging.getLogger(__name__)

# A test job: proves a request and a worker job show up in one trace (Story 1.5).
TRACE_PING_JOB = "trace_ping"

# The Agent's reply to a Customer Message (story 6.1, AR-12). The name must match worker.agent_reply.
AGENT_REPLY_JOB = "agent_reply"
# SAQ stops a job after this many seconds: 15 s lock wait + 15 s turn + 3 s for the last tool's
# transaction (it can end up to 2 s after the turn deadline) and the two short transactions
# (stories 6.2, 6.4; turn raised from 9 s in Story 7.3). It ends before the guard below fires.
# The whole chain is tested in tests/unit/test_reply_timing.py.
AGENT_REPLY_TIMEOUT_SECONDS = 33

# The guard (story 6.2): enqueued with every agent_reply, it runs 36 s later (after the job
# timeout above). If no reply was saved by then (the worker died, or the job timed out), it sends
# the FR-22 fallback. The name must match worker.agent_reply_guard. A rerun is safe: the shared
# check saves at most one fallback.
AGENT_REPLY_GUARD_JOB = "agent_reply_guard"
AGENT_REPLY_GUARD_DELAY_SECONDS = 36
AGENT_REPLY_GUARD_RETRIES = 3
# Not SAQ's 10 s default: the guard may wait for a database connection under load.
AGENT_REPLY_GUARD_TIMEOUT_SECONDS = 20


# The Booking Request expiry sweep (Story 6.9, AR-22). Every hour at minute 17 (not :00, when
# every cron in the world fires), the worker lists the Businesses with overdue requests and
# enqueues one expire_requests job per Business. The name must match worker.expire_requests.
EXPIRE_REQUESTS_JOB = "expire_requests"
EXPIRY_SWEEP_CRON = "17 * * * *"
# Not SAQ's 10 s default: a database read can wait for a connection under load, and a thread
# started by asyncio.to_thread cannot be stopped anyway. A rerun is safe: both writes are guarded.
EXPIRY_JOB_TIMEOUT_SECONDS = 60


def job_context() -> dict[str, str | None]:
    """Capture the current trace and request ID. Call it INSIDE the request, while its span is active."""
    carrier: dict[str, str] = {}
    # inject() writes the current span as a W3C "traceparent" text label into the dict.
    propagate.inject(carrier)
    return {"traceparent": carrier.get("traceparent"), "request_id": request_id_var.get()}


@lru_cache
def get_queue() -> Queue:
    # Cached: one queue client for the whole app. Tests call get_queue.cache_clear().
    return Queue.from_url(get_settings().redis_url)


async def enqueue(job_name: str, **kwargs) -> bool:
    """Send a job to the worker. Run it AFTER the commit (e.g. as a FastAPI background task).
    Returns True if sent (a duplicate key counts as sent: SAQ ignores it without an error),
    False if the queue could not be reached."""
    try:
        await get_queue().enqueue(job_name, **kwargs)
    except Exception:
        # The response is already sent, so we cannot report this to the client. Log it instead.
        logger.exception("enqueue failed", extra={"job": job_name})
        return False
    return True
