# The monthly AI wallet (story 6.10, NFR-7, AR-17): one global Redis counter of micro-dollars per
# UTC month. Each AI call RESERVES its worst-case cost first, then SETTLES (corrects) the counter
# with the real cost. At 80 % one warning line; over 100 % no call.
import logging
import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from tests.integration.test_inbox_reply import messages, row
from tests.integration.test_inbox_service import send

from app.core.db import get_engine
from app.core.redis_client import get_redis
from app.core.settings import get_settings
from app.core.tenancy import tenant_scope
from app.core.tokens import new_token
from app.modules.agent import cap, reply
from app.modules.agent.adapters.fake import FakeAI
from app.modules.inbox import service as inbox_service
from app.modules.inbox.models import Conversation, Message
from app.modules.inbox.service import HANDOFF_STARTED_TEXT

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


# ---------------------------------------------------------------- end to end: a turn that may not call the AI


def test_over_the_budget_hands_off_with_the_handoff_copy(chat):
    # The wallet is already full this month: no AI call, a person takes over.
    get_redis().set(cap.budget_key(cap.utc_month()), cap.budget_micro_usd())
    chat.send("AC not cooling")
    calls = []
    chat.answer(1, FakeAI(on_reply=lambda: calls.append(1)))
    assert calls == []  # no AI call: no cost
    message = messages(chat.conversation_id)[-1]
    assert (message.author_type, message.body) == ("system", HANDOFF_STARTED_TEXT)
    assert "budget" not in message.body.lower()
    assert row(chat.conversation_id).state == "handoff"


@pytest.fixture
def limit_of_one(monkeypatch):
    monkeypatch.setattr(reply, "MAX_AGENT_REPLIES_PER_CHAT", 1)


def test_chat_limit_hands_off_without_an_ai_call(chat, limit_of_one):
    chat.send("AC not cooling")
    chat.answer(1)
    assert len(chat.agent_bodies()) == 1
    chat.send("Still there?")
    calls = []
    chat.answer(3, FakeAI(on_reply=lambda: calls.append(1)))
    assert calls == []
    assert messages(chat.conversation_id)[-1].body == HANDOFF_STARTED_TEXT
    assert row(chat.conversation_id).state == "handoff"


def test_old_agent_replies_do_not_count(chat, limit_of_one):
    chat.send("AC not cooling")
    chat.answer(1)
    with Session(get_engine()) as session, session.begin():
        session.execute(
            update(Message)
            .where(Message.conversation_id == chat.conversation_id, Message.author_type == "agent")
            .values(created_at=datetime.now(UTC) - timedelta(hours=25))
        )
    chat.send("Still there?")
    chat.answer(3)
    assert len(chat.agent_bodies()) == 2  # the old reply is outside the 24 h window


def test_other_chats_do_not_count(chat):
    # The count is per Conversation, not per Business.
    chat.send("AC not cooling")
    chat.answer(1)
    first = chat.conversation_id
    send(chat.business_id, new_token(), "Fan not working")  # a second visitor, same Business
    with Session(get_engine()) as session:
        second = session.scalars(
            select(Conversation.id).where(Conversation.business_id == chat.business_id, Conversation.id != first)
        ).one()
    since = datetime.now(UTC) - timedelta(hours=24)
    with tenant_scope(chat.business_id), Session(get_engine()) as session:
        assert inbox_service.agent_replies_since(session, first, since) == 1
        assert inbox_service.agent_replies_since(session, second, since) == 0


def test_system_fallbacks_do_not_count(chat, limit_of_one):
    # Only Agent replies count toward the limit; the FR-22 fallback is a system Message.
    chat.send("AC not cooling")
    with tenant_scope(chat.business_id), Session(get_engine()) as session, session.begin():
        inbox_service.save_fallback_reply(session, chat.conversation_id, 1, "ai_failed")
    with Session(get_engine()) as session, session.begin():  # the team hands the chat back
        session.execute(update(Conversation).where(Conversation.id == chat.conversation_id).values(state="agent"))
    chat.send("Still there?")
    chat.answer(3)
    assert len(chat.agent_bodies()) == 1  # the fallback did not use up the one allowed reply
