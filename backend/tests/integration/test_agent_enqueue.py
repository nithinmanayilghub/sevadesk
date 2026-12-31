# The send side of an Agent reply (story 6.1, AR-12): a Customer send in an `agent` chat
# enqueues `agent_reply` AFTER the commit, and so does a give-back that leaves a Message
# unanswered. The job itself is tested in test_agent_reply.py.
import asyncio
import logging
import time
import uuid

from saq import Queue
from saq.job import Status
from tests.integration.test_chat_messages import messages_url, post
from tests.integration.test_chat_poll import conversation_of
from tests.integration.test_inbox_reply import give_back_url, messages, row, take_over_url
from tests.integration.test_tenant_isolation import _setup

from app.core import jobs
from app.core.jobs import AGENT_REPLY_GUARD_JOB, AGENT_REPLY_JOB
from app.core.redis_client import get_redis
from app.core.settings import get_settings
from app.modules.inbox import reply_dispatch
from app.modules.inbox.agent_chat import AGENT_FALLBACK_TEXT
from app.modules.inbox.conversation import ReplyJob


def test_send_enqueues_agent_reply_after_commit(client, shop, job_queue):
    post(client, shop.slug, "Fan not working")
    conversation = conversation_of(shop.business_id)
    [job] = job_queue.jobs(AGENT_REPLY_JOB)
    # The job key: one job per Customer Message; SAQ ignores a second enqueue of an unfinished key.
    assert job["key"] == f"{conversation.id}:1"
    assert job["business_id"] == str(shop.business_id)
    assert job["conversation_id"] == str(conversation.id)
    assert job["seq"] == 1
    assert job["timeout"] == 33  # 15 s lock wait + 15 s turn + margin; ends before the 36 s guard (Story 7.3)
    assert job["traceparent"] is not None  # the worker joins this request's trace


def test_send_in_handoff_enqueues_nothing(make_client, sign_up_owner, job_queue):
    owner, business_id = sign_up_owner()
    slug = _setup(owner)["chat_slug"]
    customer = make_client()
    post(customer, slug, "one")
    conversation = conversation_of(business_id)
    assert owner.post(take_over_url(conversation.id)).status_code == 200
    job_queue.calls.clear()
    post(customer, slug, "two")
    assert job_queue.jobs(AGENT_REPLY_JOB) == []  # FR-21: during a Handoff the Agent is quiet
    assert job_queue.jobs(AGENT_REPLY_GUARD_JOB) == []


def test_failed_send_enqueues_nothing(client, shop, job_queue):
    response = client.post(messages_url(shop.slug), json={"body": "", "client_message_id": None})
    assert response.status_code == 422
    assert job_queue.jobs(AGENT_REPLY_JOB) == []
    assert job_queue.jobs(AGENT_REPLY_GUARD_JOB) == []


def test_give_back_with_unanswered_message_enqueues(make_client, sign_up_owner, job_queue):
    owner, business_id = sign_up_owner()
    slug = _setup(owner)["chat_slug"]
    customer = make_client()
    post(customer, slug, "one")
    conversation = conversation_of(business_id)
    owner.post(take_over_url(conversation.id))
    post(customer, slug, "two")  # seq 2, while a person has the chat: no job
    job_queue.calls.clear()
    assert owner.post(give_back_url(conversation.id)).status_code == 200
    [job] = job_queue.jobs(AGENT_REPLY_JOB)
    assert job["key"] == f"{conversation.id}:2"  # else the Chat Page would wait forever
    assert job["seq"] == 2
    [guard] = job_queue.jobs(AGENT_REPLY_GUARD_JOB)
    assert guard["key"] == f"guard:{conversation.id}:2"


def test_give_back_with_nothing_pending_enqueues_nothing(make_client, sign_up_owner, job_queue):
    owner, business_id = sign_up_owner()
    slug = _setup(owner)["chat_slug"]
    post(make_client(), slug, "one")
    conversation = conversation_of(business_id)
    owner.post(take_over_url(conversation.id))
    owner.post(
        f"/api/v1/inbox/conversations/{conversation.id}/messages",
        json={"body": "On my way", "client_message_id": "8b6f8a64-1d3c-4a0e-9b1f-0a4c6e2d7f11"},
    )
    job_queue.calls.clear()
    owner.post(give_back_url(conversation.id))
    assert job_queue.jobs(AGENT_REPLY_JOB) == []  # the team already answered


# Story 6.2: a guard job runs 36 s (was 25 s; Story 7.3) after each enqueue. If no reply was saved by then (the
# worker crashed, or the job timed out), the guard sends the FR-22 fallback.


def a_reply_job(seq: int = 3) -> ReplyJob:
    return ReplyJob(business_id=uuid.uuid4(), conversation_id=uuid.uuid4(), seq=seq)


NO_TRACE = {"traceparent": None, "request_id": None}


def test_send_enqueues_reply_job_and_guard_with_their_settings(job_queue):
    # The interface: send(job, context). It turns one ReplyJob into the two queue jobs.
    job = a_reply_job()
    before = int(time.time())
    asyncio.run(reply_dispatch.send(job, NO_TRACE))
    after = int(time.time())
    [reply_job] = job_queue.jobs(AGENT_REPLY_JOB)
    [guard] = job_queue.jobs(AGENT_REPLY_GUARD_JOB)
    assert reply_job["key"] == f"{job.conversation_id}:3"
    assert reply_job["timeout"] == 33  # 15 s lock wait + 15 s turn + margin; ends before the guard
    assert guard["key"] == f"guard:{job.conversation_id}:3"
    assert guard["retries"] == 3  # a rerun is safe: the shared check saves at most one fallback
    assert guard["timeout"] == 20  # not SAQ's 10 s default: room to wait for a database connection
    # SAQ: whole epoch seconds. Compared with the clock just before and just after the send, so a slow
    # machine cannot fail it (CI run #257: "within 1 second of now" failed with 1.000006).
    assert before + 36 <= guard["scheduled"] <= after + 36
    for kwargs in (reply_job, guard):
        assert (kwargs["business_id"], kwargs["conversation_id"], kwargs["seq"]) == (
            str(job.business_id),
            str(job.conversation_id),
            3,
        )


def test_lost_guard_is_logged_and_the_reply_job_still_goes(job_queue, monkeypatch, caplog):
    # The guard enqueue fails but the reply job is sent: no fallback now (a reply is coming),
    # and the lost guard is logged, so an operator can see the chat has no backstop.
    real_enqueue = job_queue.enqueue

    async def guard_fails(job_name, **kwargs):
        if job_name == AGENT_REPLY_GUARD_JOB:
            raise ConnectionError("valkey blip")
        await real_enqueue(job_name, **kwargs)

    monkeypatch.setattr(job_queue, "enqueue", guard_fails)
    with caplog.at_level(logging.WARNING):
        asyncio.run(reply_dispatch.send(a_reply_job(), NO_TRACE))
    assert len(job_queue.jobs(AGENT_REPLY_JOB)) == 1
    assert [r.seq for r in caplog.records if r.getMessage() == "agent guard lost"] == [3]


def test_send_enqueues_reply_and_guard(client, shop, job_queue):
    post(client, shop.slug, "one")
    conversation = conversation_of(shop.business_id)
    [reply_job] = job_queue.jobs(AGENT_REPLY_JOB)
    [guard] = job_queue.jobs(AGENT_REPLY_GUARD_JOB)
    assert reply_job["key"] == f"{conversation.id}:1"
    assert guard["key"] == f"guard:{conversation.id}:1"
    assert guard["traceparent"] is not None  # the guard joins the send's trace too


def test_give_back_replaces_the_waiting_guard(make_client, sign_up_owner, monkeypatch):
    # [G3] Real queue. Without the abort, SAQ would ignore the new guard (same key, still
    # waiting), and the OLD guard could fire in the middle of the new turn.
    url = get_settings().redis_url
    monkeypatch.setattr(jobs, "get_queue", lambda: Queue.from_url(url))  # a fresh client per call
    owner, business_id = sign_up_owner()
    slug = _setup(owner)["chat_slug"]
    post(make_client(), slug, "one")  # guard 1 scheduled for send time + 36
    conversation = conversation_of(business_id)
    owner.post(take_over_url(conversation.id))
    time.sleep(1.1)  # so the two schedule times differ
    before = int(time.time())
    assert owner.post(give_back_url(conversation.id)).status_code == 200
    queue = Queue.from_url(url)
    guard = queue.deserialize(get_redis().get(queue.job_id(f"guard:{conversation.id}:1")))
    assert guard.status == Status.QUEUED  # waiting, not aborted
    assert before + 36 <= guard.scheduled <= int(time.time()) + 36  # the give-back's guard
    assert get_redis().zscore(queue._incomplete, guard.id) is not None


def test_lost_enqueue_sends_fallback_now(client, shop, job_queue, monkeypatch, spans):
    # Valkey blipped: no job will ever run, so the send's background task writes the fallback.
    async def broken(job_name, **kwargs):
        raise ConnectionError("valkey down")

    monkeypatch.setattr(job_queue, "enqueue", broken)
    spans.clear()
    post(client, shop.slug, "one")
    conversation = conversation_of(shop.business_id)
    assert [(m.author_type, m.body) for m in messages(conversation.id)][-1] == ("system", AGENT_FALLBACK_TEXT)
    assert row(conversation.id).state == "handoff"
    events = [e for s in spans.finished() for e in s.events if e.name == "agent.fallback"]
    assert [e.attributes["reason"] for e in events] == ["enqueue_lost"]  # visible in traces (DoD)


def test_enqueue_returns_false_on_failure(job_queue, monkeypatch):
    async def broken(job_name, **kwargs):
        raise ConnectionError("valkey down")

    assert asyncio.run(jobs.enqueue("trace_ping")) is True
    monkeypatch.setattr(job_queue, "enqueue", broken)
    assert asyncio.run(jobs.enqueue("trace_ping")) is False


def test_guard_lookup_failure_still_enqueues_both(client, shop, job_queue, monkeypatch):
    # Valkey fails while we look for an old guard: the send must still get its reply job and guard.
    async def broken(key):
        raise ConnectionError("valkey blip")

    monkeypatch.setattr(job_queue, "job", broken)
    post(client, shop.slug, "one")
    assert len(job_queue.jobs(AGENT_REPLY_JOB)) == 1
    assert len(job_queue.jobs(AGENT_REPLY_GUARD_JOB)) == 1
