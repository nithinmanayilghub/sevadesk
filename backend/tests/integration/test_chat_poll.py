# The Chat Page poll (story 4.2, AD-7): GET /chat/{slug}/messages?cursor=…
# It answers with only the Messages after the cursor, a snapshot, and a new cursor.
# Each TestClient is one browser: it keeps its cookies, like a real one.
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import event, func, select, update
from sqlalchemy.orm import Session
from tests.integration.conftest import assert_not_found
from tests.integration.test_chat_messages import messages_url, post
from tests.integration.test_tenant_isolation import _setup

from app.core.db import get_engine
from app.core.redis_client import get_redis
from app.core.settings import get_settings
from app.core.versions import version_key
from app.modules.inbox import poll as poll_module
from app.modules.inbox.models import Conversation, Message, VisitorToken
from app.modules.inbox.repository import MessageRepository
from app.modules.inbox.schemas import ChatCursor


def poll(client, slug: str, cursor: str | None = None) -> dict:
    params = {} if cursor is None else {"cursor": cursor}
    response = client.get(messages_url(slug), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def seqs(answer: dict) -> list[int]:
    return [m["seq"] for m in answer["messages"]]


def conversation_of(business_id: uuid.UUID) -> Conversation:
    with Session(get_engine()) as session:
        return session.scalars(select(Conversation).where(Conversation.business_id == business_id)).one()


def test_first_poll_returns_all_and_a_cursor(client, shop):
    post(client, shop.slug, "one")
    post(client, shop.slug, "two")
    answer = poll(client, shop.slug)
    assert answer["changed"] is True
    assert seqs(answer) == [1, 2]
    assert answer["snapshot"] == {
        "conversation_state": "agent",
        "reply_pending": True,
        "booking": None,
    }
    assert answer["cursor"] is not None


def test_snapshot_reply_pending(make_client, sign_up_owner):
    # Behaviour: reply_pending is true exactly while the Agent still owes the Customer a reply.
    # Imported here: test_inbox_reply imports this file (no import loop).
    from tests.integration.test_inbox_reply import take_over

    from app.core.tenancy import tenant_scope
    from app.modules.inbox import agent_chat

    owner, business_id = sign_up_owner()
    slug = _setup(owner)["chat_slug"]
    customer = make_client()
    post(customer, slug, "one")
    assert poll(customer, slug)["snapshot"]["reply_pending"] is True
    conversation = conversation_of(business_id)
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        assert agent_chat.save_agent_reply(session, conversation.id, 1, "Hello!") is not None
    assert poll(customer, slug)["snapshot"]["reply_pending"] is False
    post(customer, slug, "two")
    take_over(business_id, conversation.id)
    assert poll(customer, slug)["snapshot"]["reply_pending"] is False  # a person has the chat


def test_poll_with_cursor_returns_only_new(client, shop):
    post(client, shop.slug)
    post(client, shop.slug)
    cursor = poll(client, shop.slug)["cursor"]
    post(client, shop.slug)
    assert seqs(poll(client, shop.slug, cursor)) == [3]


def test_no_conversation_has_no_cursor(client, shop):
    assert poll(client, shop.slug) == {"changed": True, "messages": [], "snapshot": None, "cursor": None}


def test_version_is_read_before_messages(client, shop, monkeypatch):
    post(client, shop.slug)
    key = version_key(shop.business_id, conversation_of(shop.business_id).id)
    real_list_after = MessageRepository.list_after

    def send_commits_in_between(self, conversation_id, after_seq):
        get_redis().incr(key)  # as if another send committed and bumped right now
        return real_list_after(self, conversation_id, after_seq)

    monkeypatch.setattr(MessageRepository, "list_after", send_commits_in_between)
    cursor = ChatCursor.parse(poll(client, shop.slug)["cursor"])
    # The cursor holds the number from BEFORE the Messages were read, so the next poll reads again.
    assert cursor.version != int(get_redis().get(key))


def test_cursor_after_seq_is_the_last_listed_seq(client, shop, monkeypatch):
    post(client, shop.slug)
    conversation_id = conversation_of(shop.business_id).id
    real_list_after = MessageRepository.list_after

    def agent_reply_commits_in_between(self, conv_id, after_seq):
        # Another transaction saves seq 2 AFTER the poll read the Conversation (last_seq was 1).
        with Session(get_engine()) as other, other.begin():
            other.execute(update(Conversation).where(Conversation.id == conversation_id).values(last_seq=2))
            other.add(
                Message(
                    business_id=shop.business_id,
                    conversation_id=conversation_id,
                    seq=2,
                    author_type="agent",
                    body="Hello",
                    lang="en",
                )
            )
        return real_list_after(self, conv_id, after_seq)

    monkeypatch.setattr(MessageRepository, "list_after", agent_reply_commits_in_between)
    answer = poll(client, shop.slug)
    assert seqs(answer) == [1, 2]
    assert ChatCursor.parse(answer["cursor"]).after_seq == 2  # not the older last_seq (1): no repeat


def test_forged_high_after_seq_still_sees_new_messages(client, shop):
    post(client, shop.slug)
    forged = ChatCursor(business_id=shop.business_id, after_seq=999_999_999, version=0).format()
    answer = poll(client, shop.slug, forged)
    assert seqs(answer) == []
    post(client, shop.slug, "after the forged cursor")
    assert [m["body"] for m in poll(client, shop.slug, answer["cursor"])["messages"]] == ["after the forged cursor"]


def _row_counts(business_id: uuid.UUID) -> tuple[int, ...]:
    with Session(get_engine()) as session:
        return tuple(
            session.scalar(select(func.count()).select_from(model).where(model.business_id == business_id))
            for model in (VisitorToken, Conversation, Message)
        )


def test_poll_writes_no_database_rows(client, make_client, shop):
    post(client, shop.slug)
    before = _row_counts(shop.business_id)
    poll(client, shop.slug)
    poll(make_client(), shop.slug)  # a new browser too: a GET makes no visitor row (AD-5)
    assert _row_counts(shop.business_id) == before


# --- The fast "no change" path and the poll limit (story 4.2, Task 3) ---


@contextmanager
def postgres_use() -> Iterator[dict[str, int]]:
    """Count Postgres use inside the block: connections taken from the pool, and SQL statements."""
    used = {"checkouts": 0, "statements": 0}

    def on_checkout(*_):
        used["checkouts"] += 1

    def on_statement(*_):
        used["statements"] += 1

    engine = get_engine()
    event.listen(engine, "checkout", on_checkout)
    event.listen(engine, "before_cursor_execute", on_statement)
    try:
        yield used
    finally:
        event.remove(engine, "checkout", on_checkout)
        event.remove(engine, "before_cursor_execute", on_statement)


def test_no_change_poll_skips_postgres(client, shop):
    post(client, shop.slug)
    cursor = poll(client, shop.slug)["cursor"]
    with postgres_use() as used:
        answer = poll(client, shop.slug, cursor)
    assert answer == {"changed": False, "messages": [], "snapshot": None, "cursor": cursor}
    assert used == {"checkouts": 0, "statements": 0}


def test_change_after_send_takes_slow_path(client, shop):
    post(client, shop.slug)
    cursor = poll(client, shop.slug)["cursor"]
    post(client, shop.slug, "new one")
    answer = poll(client, shop.slug, cursor)
    assert answer["changed"] is True
    assert [m["body"] for m in answer["messages"]] == ["new one"]


def test_missing_version_key_is_slow_once_then_fast(client, shop):
    post(client, shop.slug)
    cursor = poll(client, shop.slug)["cursor"]
    get_redis().delete(version_key(shop.business_id, conversation_of(shop.business_id).id))
    answer = poll(client, shop.slug, cursor)
    assert answer["changed"] is True  # no version in Redis: never "no change"
    with postgres_use() as used:
        assert poll(client, shop.slug, answer["cursor"])["changed"] is False
    assert used["checkouts"] == 0


def test_forged_business_id_counts_nothing(client, shop):
    post(client, shop.slug)
    poll(client, shop.slug)  # writes the map for the real Business
    forged_id = uuid.uuid4()
    forged = ChatCursor(business_id=forged_id, after_seq=0, version=1).format()
    assert seqs(poll(client, shop.slug, forged)) == [1]  # the slow path, for the slug's own Business
    assert list(get_redis().scan_iter(f"chat_poll:ip:{forged_id}:*")) == []
    assert list(get_redis().scan_iter(f"chat_poll:ip:{shop.business_id}:*")) != []


def test_cursor_from_other_business_is_ignored(client, shop, sign_up_owner):
    owner_b, _ = sign_up_owner()
    b_slug = _setup(owner_b)["chat_slug"]
    post(client, b_slug)
    post(client, b_slug)
    post(client, shop.slug, "for A")
    b_cursor = poll(client, b_slug)["cursor"]  # after_seq 2, in Business B
    answer = poll(client, shop.slug, b_cursor)
    assert answer["changed"] is True
    assert [m["body"] for m in answer["messages"]] == ["for A"]  # from seq 1, not after B's seq 2


def test_cursor_with_another_cookie_is_slow(client, make_client, shop):
    post(client, shop.slug)
    cursor = poll(client, shop.slug)["cursor"]
    other = make_client()
    poll(other, shop.slug)  # browser 2 gets its own cookie, and has no chat
    assert poll(other, shop.slug, cursor)["messages"] == []


def test_bad_cursor_is_a_full_poll(client, shop):
    post(client, shop.slug)
    post(client, shop.slug)
    assert seqs(poll(client, shop.slug, "garbage")) == [1, 2]
    response = client.get(messages_url(shop.slug), params={"cursor": "v" * 200})
    assert response.status_code == 422


def test_unknown_slug_with_a_cursor_is_not_found(client, shop):
    post(client, shop.slug)
    cursor = poll(client, shop.slug)["cursor"]  # a good cursor and map entry, for another slug
    assert_not_found(client.get(messages_url("no-such-slug"), params={"cursor": cursor}))


@pytest.mark.parametrize("path", ["fast", "slow"])
def test_poll_limit_returns_429(client, shop, monkeypatch, path):
    post(client, shop.slug)
    cursor = poll(client, shop.slug)["cursor"]  # poll 1 (slow)
    monkeypatch.setattr(poll_module, "CHAT_POLL_IP_LIMIT", 2)
    params = {"cursor": cursor} if path == "fast" else {}
    assert client.get(messages_url(shop.slug), params=params).status_code == 200  # poll 2
    response = client.get(messages_url(shop.slug), params=params)  # poll 3
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "too_many_polls"
    assert response.json()["error"]["message"] == "Too many requests. Please wait a minute."
    assert int(response.headers["Retry-After"]) > 0


@pytest.mark.parametrize("with_cursor", [True, False], ids=["fast", "slow"])
def test_poll_fails_closed_without_redis(make_client, shop, monkeypatch, with_cursor):
    browser = make_client(raise_server_exceptions=False)
    post(browser, shop.slug)
    cursor = poll(browser, shop.slug)["cursor"]
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")  # port 1 refuses at once
    get_settings.cache_clear()
    get_redis.cache_clear()
    response = browser.get(messages_url(shop.slug), params={"cursor": cursor} if with_cursor else {})
    assert response.status_code == 503
    assert response.json()["error"] == {
        "code": "dependency_unavailable",
        "message": "Chat is not available right now. Please try again.",
    }


def test_snapshot_has_booking_state(make_client, sign_up_owner, monkeypatch):
    # Behaviour (Story 6.6): the snapshot carries the chat's Booking state, so the Chat Page can show
    # "Request sent ✓". The request bumps the chat's version: a poll with the old cursor sees it.
    # Imported here: these test files import this file (no import loop).
    from tests.integration.booking_helpers import NOW, make_shop
    from tests.integration.test_booking_requests import free_starts, request
    from tests.integration.test_price_quotes import accept, quote

    from app.modules.business import service as business_service

    monkeypatch.setattr(business_service, "_now", lambda: NOW)
    owner, business_id, service_id = make_shop(sign_up_owner)
    slug = _setup(owner)["chat_slug"]
    customer = make_client()
    post(customer, slug, "hi")
    first = poll(customer, slug)
    assert first["snapshot"]["booking"] is None  # no Booking yet: one null, not a null pair

    chat = conversation_of(business_id).id
    with Session(get_engine()) as session, session.begin():
        session.execute(update(Conversation).where(Conversation.id == chat).values(address="12 MG Road"))
    quote_id = quote(business_id, chat, service_id).quote_id
    assert accept(business_id, chat, quote_id)
    request(business_id, chat, quote_id, min(free_starts(business_id, service_id)))

    after = poll(customer, slug, first["cursor"])
    assert after["changed"] is True
    assert after["snapshot"]["booking"]["state"] == "requested"
    # Story 6.9: with an open request, the snapshot also says WHEN it expires (UTC, 12 h after
    # NOW), so the Chat Page can flip to "Not confirmed…" by itself, without a new poll.
    assert after["snapshot"]["booking"]["expires_at"] == "2026-11-30T06:30:00Z"

    # Once it is confirmed, there is no expiry to show.
    from tests.integration.booking_helpers import owner_actor

    from app.core.tenancy import tenant_scope
    from app.modules.bookings import service as bookings_service
    from app.modules.bookings.models import Booking

    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        booking_id = session.scalars(select(Booking.id).where(Booking.conversation_id == chat)).one()
        bookings_service.confirm_request(session, owner_actor(business_id), booking_id, None)
    confirmed = poll(customer, slug, after["cursor"])
    assert confirmed["snapshot"]["booking"]["state"] == "confirmed"
    assert confirmed["snapshot"]["booking"]["expires_at"] is None
