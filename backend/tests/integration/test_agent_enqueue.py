# The send side of an Agent reply (story 6.1, AR-12): a Customer send in an `agent` chat
# enqueues `agent_reply` AFTER the commit, and so does a give-back that leaves a Message
# unanswered. The job itself is tested in test_agent_reply.py.
from tests.integration.test_chat_messages import messages_url, post
from tests.integration.test_chat_poll import conversation_of
from tests.integration.test_inbox_reply import give_back_url, take_over_url
from tests.integration.test_tenant_isolation import _setup

from app.core.jobs import AGENT_REPLY_JOB


def test_send_enqueues_agent_reply_after_commit(client, shop, job_queue):
    post(client, shop.slug, "Fan not working")
    conversation = conversation_of(shop.business_id)
    [job] = job_queue.jobs(AGENT_REPLY_JOB)
    # The job key: one job per Customer Message; SAQ ignores a second enqueue of an unfinished key.
    assert job["key"] == f"{conversation.id}:1"
    assert job["business_id"] == str(shop.business_id)
    assert job["conversation_id"] == str(conversation.id)
    assert job["seq"] == 1
    assert job["timeout"] == 75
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


def test_failed_send_enqueues_nothing(client, shop, job_queue):
    response = client.post(messages_url(shop.slug), json={"body": "", "client_message_id": None})
    assert response.status_code == 422
    assert job_queue.jobs(AGENT_REPLY_JOB) == []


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
