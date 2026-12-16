# The daily AI-call cap per Business (story 6.3, AD-12, NFR-7): a Redis counter per Business per
# UTC day. INCR first, then compare, so many jobs at once can never all slip past the cap.
# Over the cap the chat goes to a person with the Handoff copy; no word about a cap.
import uuid
from datetime import date

import pytest
import redis
from tests.integration.test_inbox_reply import messages, row

from app.core.redis_client import get_redis
from app.core.settings import get_settings
from app.modules.agent import cap
from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import AIFailed
from app.modules.inbox.agent_chat import AGENT_FALLBACK_TEXT, HANDOFF_STARTED_TEXT

DAY = date(2026, 12, 2)


@pytest.fixture
def cap_of_two(migrated_db, monkeypatch):
    """A small cap, so a test reaches it in a few calls."""
    monkeypatch.setattr(get_settings(), "agent_daily_cap", 2)


def newest(chat):
    return messages(chat.conversation_id)[-1]


def test_cap_key_shape():
    business_id = uuid.UUID("11111111-2222-3333-4444-555555555555")
    assert cap.cap_key(business_id, DAY) == "cap:11111111-2222-3333-4444-555555555555:2026-12-02"


def test_cap_allows_up_to_cap_then_refuses(cap_of_two):
    business_id = uuid.uuid4()
    assert [cap.take_ai_call(business_id, DAY) for _ in range(3)] == [True, True, False]


def test_cap_counts_each_business_alone(cap_of_two):
    full, other = uuid.uuid4(), uuid.uuid4()
    for _ in range(2):
        cap.take_ai_call(full, DAY)
    assert cap.take_ai_call(full, DAY) is False
    assert cap.take_ai_call(other, DAY) is True


def test_cap_resets_on_a_new_day(cap_of_two):
    business_id = uuid.uuid4()
    for _ in range(3):
        cap.take_ai_call(business_id, DAY)
    assert cap.take_ai_call(business_id, date(2026, 12, 3)) is True


def test_cap_key_gets_a_ttl(cap_of_two):
    # Without an expiry, Redis would keep one key per Business per day forever.
    business_id = uuid.uuid4()
    cap.take_ai_call(business_id, DAY)
    assert 0 < get_redis().ttl(cap.cap_key(business_id, DAY)) <= cap.CAP_TTL_SECONDS


def test_over_cap_hands_off_with_handoff_copy(chat, cap_of_two):
    for _ in range(2):
        cap.take_ai_call(chat.business_id)  # today's counter (UTC) is now at the cap
    chat.send("AC not cooling")
    calls = []
    chat.answer(1, FakeAI(on_reply=lambda: calls.append(1)))
    assert calls == []  # no AI call: no cost
    message = newest(chat)
    assert (message.author_type, message.body) == ("system", HANDOFF_STARTED_TEXT)
    assert "cap" not in message.body.lower()
    assert row(chat.conversation_id).state == "handoff"


def test_redis_down_fails_closed(chat, monkeypatch):
    # We cannot count, so we do not spend (NFR-7): no AI call, the FR-22 copy at once.
    def down(business_id, today=None):
        raise redis.exceptions.ConnectionError("down")

    monkeypatch.setattr(cap, "take_ai_call", down)
    chat.send("AC not cooling")
    calls = []
    chat.answer(1, FakeAI(on_reply=lambda: calls.append(1)))
    assert calls == []
    assert newest(chat).body == AGENT_FALLBACK_TEXT
    assert row(chat.conversation_id).state == "handoff"


def test_under_cap_reply_counts_one(chat):
    chat.send("AC not cooling")
    chat.answer(1)
    assert chat.agent_bodies() == ["Fake reply: AC not cooling"]
    assert int(get_redis().get(cap.cap_key(chat.business_id, cap.utc_today()))) == 1


def test_failed_ai_call_still_uses_a_slot(chat):
    # "Every call counts, also one that fails": the provider may still bill it (cap.py).
    class Refuses:
        model_id = "stub"
        max_output_tokens = 0

        def reply(self, system, turns, timeout_seconds, **_):
            raise AIFailed("refusal", 5, 3)

    chat.send("AC not cooling")
    chat.answer(1, Refuses())
    assert newest(chat).body == AGENT_FALLBACK_TEXT
    assert int(get_redis().get(cap.cap_key(chat.business_id, cap.utc_today()))) == 1
