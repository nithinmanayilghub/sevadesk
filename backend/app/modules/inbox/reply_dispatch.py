# Sending an Agent reply (stories 6.1, 6.2, AR-12): the one module that turns a ReplyJob into
# queue jobs. Internal to inbox: only inbox's router calls it, after the commit.
#
# The promise it keeps: after a send, the Customer gets a reply or the FR-22 fallback.
# send() does four steps, in this order:
# 1. Abort a guard still waiting under the same key (a give back of an old Message): SAQ
#    would ignore the new guard, and the old one could fire in the middle of the new turn.
# 2. Enqueue agent_reply (the worker answers).
# 3. Enqueue its guard, 36 s later (it saves the fallback if the worker crashed or timed out).
# 4. If step 2 failed, no reply will come: save the fallback now.
#
# The queue settings and job keys live here, not in service.py: the service decides WHETHER
# a reply is owed, this module decides HOW it is sent. Job keys are an AD-3 exception
# (SAQ adds its own prefix, and the conversation UUID is unique across Businesses).
import asyncio
import logging
import time

from saq.job import TERMINAL_STATUSES
from sqlalchemy.orm import Session

from app.core import jobs
from app.core.db import get_engine
from app.core.jobs import (
    AGENT_REPLY_GUARD_DELAY_SECONDS,
    AGENT_REPLY_GUARD_JOB,
    AGENT_REPLY_GUARD_RETRIES,
    AGENT_REPLY_GUARD_TIMEOUT_SECONDS,
    AGENT_REPLY_JOB,
    AGENT_REPLY_TIMEOUT_SECONDS,
    enqueue,
)
from app.core.tenancy import tenant_scope
from app.modules.inbox import agent_chat
from app.modules.inbox.conversation import ReplyJob

logger = logging.getLogger(__name__)


async def send(job: ReplyJob, context: dict) -> None:
    """Send the reply job and its guard. Run it AFTER the commit, as a background task.
    context is job_context() from the request, so the worker joins the same trace."""
    await _replace_waiting_guard(job)
    sent = await enqueue(AGENT_REPLY_JOB, **_reply_kwargs(job), **context)
    if not await enqueue(AGENT_REPLY_GUARD_JOB, **_guard_kwargs(job), **context):
        # A reply may still come, so no fallback now. But if that worker also crashes, the
        # chat has no backstop: log it, so it can be seen.
        logger.error("agent guard lost", extra={"seq": job.seq})
    if not sent:
        # A short Valkey blip. Known limit: if Valkey is fully down, an open page may not see
        # the fallback until a reload (the version bump needs Valkey too). A send cannot get
        # here then: the rate limit fails closed.
        await asyncio.to_thread(_save_fallback_now, job)


def _reply_kwargs(job: ReplyJob) -> dict:
    # The key makes one job per Customer Message: SAQ ignores a second enqueue of a key whose
    # job is not finished yet. Plain strings: the job payload is JSON.
    return {
        "key": f"{job.conversation_id}:{job.seq}",
        "timeout": AGENT_REPLY_TIMEOUT_SECONDS,
        **_payload(job),
    }


def _guard_key(job: ReplyJob) -> str:
    return f"guard:{job.conversation_id}:{job.seq}"


def _guard_kwargs(job: ReplyJob) -> dict:
    # The guard waits in Valkey until "scheduled" (epoch seconds), so it still runs after a
    # worker restart. That is why it covers a crashed worker, and a hook could not.
    return {
        "key": _guard_key(job),
        "scheduled": int(time.time()) + AGENT_REPLY_GUARD_DELAY_SECONDS,
        "retries": AGENT_REPLY_GUARD_RETRIES,
        "timeout": AGENT_REPLY_GUARD_TIMEOUT_SECONDS,
        **_payload(job),
    }


def _payload(job: ReplyJob) -> dict:
    # The names must match worker.agent_reply and worker.agent_reply_guard.
    return {"business_id": str(job.business_id), "conversation_id": str(job.conversation_id), "seq": job.seq}


async def _replace_waiting_guard(job: ReplyJob) -> None:
    queue = jobs.get_queue()  # through the module, so tests can swap in a fake queue
    try:
        old_guard = await queue.job(_guard_key(job))
        if old_guard is not None and old_guard.status not in TERMINAL_STATUSES:
            await queue.abort(old_guard, "replaced")  # also frees the key for the new guard
    except Exception:
        logger.exception("guard replace failed")  # the old guard's fallback check still holds


def _save_fallback_now(job: ReplyJob) -> None:
    # This background task is an entry point, so it owns its transaction (AD-15).
    with tenant_scope(job.business_id), Session(get_engine()) as session, session.begin():
        agent_chat.save_fallback_reply(session, job.conversation_id, job.seq, "enqueue_lost")
