# Saved Answers (story 10.2): each answer is kept with its question, and only the newest 100 stay.
# The AI is scripted (TwoStepAI). The fixed clock: "now" is Mon 30 Nov 2026 00:00 in India.
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import HOUR, MON_10, NOW, book, fixed_clock, make_shop, owner_actor
from tests.integration.conftest import membership_of
from tests.integration.test_assistant_api import TwoStepAI, _ask, use_ai
from tests.integration.test_booking_requests import sql

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import AIFailed
from app.modules.assistant import service
from app.modules.assistant.models import SavedAnswer
from app.modules.assistant.repository import MAX_SAVED, SavedAnswerRepository

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock", "use_ai"]  # imported so pytest can find the fixtures by name


def _saved(business_id: uuid.UUID) -> list[SavedAnswer]:
    """Every saved row of this Business, the oldest first."""
    with Session(get_engine()) as session:
        rows = select(SavedAnswer).where(SavedAnswer.business_id == business_id).order_by(SavedAnswer.asked_at)
        return list(session.scalars(rows))


def _save(business_id: uuid.UUID, count: int = 1, asked_at=NOW, question: str = "old") -> None:
    """Put `count` rows straight into the table, named "old 1", "old 2", …, each a minute older."""
    sql(
        "INSERT INTO saved_answers (id, business_id, membership_id, asked_at, question, request, result) "
        "SELECT gen_random_uuid(), :b, :m, CAST(:at AS timestamptz) - n * interval '1 minute', :q || ' ' || n, "
        "'{\"topic\": \"completed_jobs\"}', '{}' FROM generate_series(1, :n) AS n",
        b=business_id, m=membership_of(business_id), at=asked_at, q=question, n=count,
    )  # fmt: skip


def test_an_answer_is_saved_with_everything(sign_up_owner, use_ai):
    owner, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10 - timedelta(days=5), "completed")
    use_ai(TwoStepAI(topic="completed_jobs", period={"kind": "last_week"}))

    answer = _ask(owner, "Did 98765 43210 get a job last week?").json()

    [row] = _saved(business_id)
    assert row.question == "Did ******3210 get a job last week?"
    # The word, not its dates: "Ask again" next month must mean the new last week.
    assert row.request == {"topic": "completed_jobs", "period": {"kind": "last_week"}}
    assert (row.asked_at, row.membership_id) == (NOW, membership_of(business_id))
    assert row.words == answer["words"] == "You finished 1 job."
    assert row.result == {key: value for key, value in answer.items() if key != "words"}


def test_an_answer_without_words_is_saved_too(sign_up_owner, use_ai):
    owner, business_id, _ = make_shop(sign_up_owner)
    use_ai(TwoStepAI("You finished 9 jobs.", topic="completed_jobs"))
    assert _ask(owner).status_code == 200
    [row] = _saved(business_id)
    assert row.words is None and row.result["answered"] is True


def test_a_question_without_an_answer_is_not_saved(sign_up_owner, use_ai):
    owner, business_id, _ = make_shop(sign_up_owner)

    def fail():
        raise AIFailed("error")

    use_ai(TwoStepAI(topic="cannot_answer"))
    assert _ask(owner).json()["answered"] is False
    use_ai(FakeAI(on_reply=fail))
    assert _ask(owner).status_code == 503
    assert _saved(business_id) == []


def test_the_newest_100_stay(sign_up_owner, use_ai):
    owner, business_id, _ = make_shop(sign_up_owner)
    _, other_id, _ = make_shop(sign_up_owner)
    _save(business_id, MAX_SAVED)
    _save(other_id, 3, asked_at=NOW - timedelta(days=90))  # older than everything in the first Business
    use_ai(TwoStepAI(topic="completed_jobs"))

    assert _ask(owner, "new question").status_code == 200

    questions = [row.question for row in _saved(business_id)]
    assert len(questions) == MAX_SAVED == 100
    assert questions[0] == "old 99"  # "old 100", the oldest, is gone
    assert questions[-1] == "new question"
    assert len(_saved(other_id)) == 3


def test_trim_and_save_are_one_transaction(sign_up_owner, use_ai, monkeypatch):
    _, business_id, _ = make_shop(sign_up_owner)
    use_ai(TwoStepAI(topic="completed_jobs"))

    def broken(self):
        raise RuntimeError("trim failed")

    monkeypatch.setattr(SavedAnswerRepository, "trim", broken)
    with pytest.raises(RuntimeError, match="trim failed"):
        service.ask(owner_actor(business_id), "How many jobs?")
    assert _saved(business_id) == []


def test_newest_first_and_only_this_business(sign_up_owner):
    _, business_id, _ = make_shop(sign_up_owner)
    _, other_id, _ = make_shop(sign_up_owner)
    _save(business_id, 2)
    _save(other_id, asked_at=NOW + HOUR, question="other")
    with Session(get_engine()) as session, tenant_scope(business_id):
        assert [row.question for row in SavedAnswerRepository(session).newest()] == ["old 1", "old 2"]


def test_newest_of_a_member_starts_at_the_given_moment(sign_up_owner):
    # The follow-up rule: midnight itself is today, one second before is not.
    _, business_id, _ = make_shop(sign_up_owner)
    _save(business_id, 2)
    asked_at = NOW - timedelta(minutes=1)  # the moment of "old 1"
    me = membership_of(business_id)
    with Session(get_engine()) as session, tenant_scope(business_id):
        answers = SavedAnswerRepository(session)
        assert answers.newest_of(me, asked_at).question == "old 1"
        assert answers.newest_of(me, asked_at + timedelta(seconds=1)) is None
        assert answers.newest_of(uuid.uuid7(), asked_at) is None  # another member asked nothing
