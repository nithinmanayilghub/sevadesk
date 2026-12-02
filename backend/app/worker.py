# The SAQ background worker: a heartbeat every 10 s, the trace_ping job, and the Agent's
# agent_reply job (story 6.1), and its guard (story 6.2). Run: saq app.worker.settings
import asyncio
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import redis.asyncio
from saq import CronJob, Queue

from app.core.health import HEARTBEAT_KEY, HEARTBEAT_TTL_SECONDS
from app.core.settings import get_settings
from app.core.telemetry import flush_telemetry, job_span, setup_telemetry
from app.modules.agent import reply
from app.modules.agent.ai import get_ai
from app.modules.agent.llm_trace import get_langfuse

logger = logging.getLogger(__name__)


async def write_heartbeat(ctx: dict) -> None:
    # Store the current time; the key expires on its own if the worker stops.
    # Not traced: a span every 10 s would only be noise.
    await ctx["redis"].set(HEARTBEAT_KEY, datetime.now(UTC).isoformat(), ex=HEARTBEAT_TTL_SECONDS)


async def trace_ping(ctx: dict, *, traceparent: str | None = None, request_id: str | None = None) -> None:
    # The name must match core.jobs.TRACE_PING_JOB. The span joins the request's trace.
    with job_span("trace_ping", traceparent, request_id):
        logger.info("trace ping received")


async def agent_reply(
    ctx: dict,
    *,
    business_id: str,
    conversation_id: str,
    seq: int,
    traceparent: str | None = None,
    request_id: str | None = None,
) -> None:
    # The name must match core.jobs.AGENT_REPLY_JOB. The span joins the send request's trace.
    with job_span("agent_reply", traceparent, request_id):
        # reply.answer blocks (database, Redis lock, AI call), so it runs in a thread: the
        # worker's event loop stays free for the heartbeat and other jobs. to_thread copies
        # the context, so the database and AI spans join this job's span.
        # A thread cannot be stopped: after a SAQ timeout cancels this job, the thread may still
        # finish its AI call. That is safe only because save_agent_reply checks again under the
        # row lock, and the guard's fallback has moved the chat to Handoff by then (story 6.2).
        # The lock wait counts from when the job started (SAQ stores epoch milliseconds).
        job = ctx["job"]
        # NFR-3: how long the job waited for a free worker (both times are epoch ms).
        logger.info("agent job started", extra={"queue_wait_ms": job.started - job.queued, "seq": seq})
        started_at = job.started / 1000
        await asyncio.to_thread(
            reply.answer, uuid.UUID(business_id), uuid.UUID(conversation_id), seq, get_ai(), started_at
        )


async def agent_reply_guard(
    ctx: dict,
    *,
    business_id: str,
    conversation_id: str,
    seq: int,
    traceparent: str | None = None,
    request_id: str | None = None,
) -> None:
    # The name must match core.jobs.AGENT_REPLY_GUARD_JOB (story 6.2). It runs 25 s after the
    # enqueue. If agent_reply saved nothing (its worker died, or it timed out), the Customer
    # gets the FR-22 fallback now. If a reply was saved, the shared check makes this a no-op.
    with job_span("agent_reply_guard", traceparent, request_id):
        await asyncio.to_thread(
            reply.fallback_if_still_owed, uuid.UUID(business_id), uuid.UUID(conversation_id), seq, "guard"
        )


# SAQ runs up to this many jobs at once in one worker.
WORKER_CONCURRENCY = 10


def use_job_threads() -> None:
    """Give the event loop enough threads for asyncio.to_thread. Python's default pool has
    only cpu + 4 threads (5 on one CPU): fewer than the jobs SAQ runs at once, so the guard
    could wait for a thread and miss the 30 s promise. Twice the job slots: a thread can
    outlive its job after a SAQ timeout (it cannot be stopped)."""
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=2 * WORKER_CONCURRENCY))


async def startup(ctx: dict) -> None:
    setup_telemetry("sevadesk-worker")  # first, so every log line after this is JSON
    use_job_threads()
    ctx["redis"] = redis.asyncio.Redis.from_url(get_settings().redis_url)
    # Fail at start, not on the first Customer Message: a missing AI_PROVIDER / AI_MODEL, or
    # Groq outside local/dev, stops the worker here with a clear error (AD-11).
    get_ai()
    get_langfuse()  # story 6.3: build the Langfuse client once, before the first job


async def shutdown(ctx: dict) -> None:
    await ctx["redis"].aclose()
    get_langfuse().flush()  # story 6.3: send AI call records still waiting in memory
    flush_telemetry()  # send spans still waiting in memory before the worker exits


# SAQ reads this dict. The cron's 6th field is seconds: "*/10" = every 10 s.
settings = {
    "queue": Queue.from_url(get_settings().redis_url),
    "functions": [trace_ping, agent_reply, agent_reply_guard],
    "concurrency": WORKER_CONCURRENCY,
    "cron_jobs": [CronJob(write_heartbeat, cron="* * * * * */10")],
    "startup": startup,
    "shutdown": shutdown,
}
