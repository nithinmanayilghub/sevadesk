# Saved Answers (story 10.2): each answer is kept with its question, and only the newest 100 stay.
# The AI is scripted (TwoStepAI). The fixed clock: "now" is Mon 30 Nov 2026 00:00 in India.
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import HOUR, MON_10, NOW, book, fixed_clock, make_shop, owner_actor
from tests.integration.conftest import assert_not_found, membership_of
from tests.integration.test_assistant_api import RecordingAI, TwoStepAI, _ask, use_ai
from tests.integration.test_booking_requests import sql

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.accounts.models import Membership
from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import AIConfigError, AIFailed
from app.modules.assistant import service
from app.modules.assistant.models import SavedAnswer
from app.modules.assistant.repository import MAX_SAVED, SavedAnswerRepository
from app.modules.business import service as business_service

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


LIST_URL = "/api/v1/assistant/saved-answers"
FULL_QUESTION = "Please ask the full question. For example:"


def _second_owner(invite_member, owner):
    """A second Owner in the same Business. An invite cannot make one, so the Role is written
    straight into the table."""
    second = invite_member(owner, ["staff"])
    with Session(get_engine()) as session, session.begin():
        session.execute(update(Membership).where(Membership.id == second.membership_id).values(roles=["owner"]))
    return second


def _ask_again(client, saved_answer_id):
    return client.post(f"{LIST_URL}/{saved_answer_id}/ask-again")


def test_follow_up_gets_only_the_newest_question_of_today(sign_up_owner, use_ai, monkeypatch):
    owner, business_id, _ = make_shop(sign_up_owner)
    use_ai(TwoStepAI(topic="new_conversations"))
    _ask(owner, "zebra question")
    monkeypatch.setattr(business_service, "_now", lambda: NOW + HOUR)
    use_ai(TwoStepAI(topic="completed_jobs", period={"kind": "last_week"}))
    _ask(owner, "Did 98765 43210 get a job?")
    ai = RecordingAI(follow_up=True, topic="completed_jobs", period={"kind": "last_month"})
    use_ai(ai)

    assert _ask(owner, "And last month?").json()["answered"] is True

    assert "Did ******3210 get a job?" in ai.sent and '"kind":"last_week"' in ai.sent
    assert "zebra" not in ai.sent and "98765" not in ai.sent
    # The follow-up is saved as a full request, so the next follow-up can start from it.
    assert [row.request for row in _saved(business_id) if row.question == "And last month?"] == [
        {"topic": "completed_jobs", "period": {"kind": "last_month"}}
    ]


def test_yesterday_just_before_midnight_is_not_used(sign_up_owner, use_ai, monkeypatch):
    owner, business_id, _ = make_shop(sign_up_owner)
    _save(business_id, question="zebra")  # Sunday 23:59
    monkeypatch.setattr(business_service, "_now", lambda: NOW + timedelta(minutes=1))  # Monday 00:01
    ai = RecordingAI(follow_up=True, topic="completed_jobs")
    use_ai(ai)

    answer = _ask(owner, "And last month?").json()

    assert (answer["answered"], answer["text"]) == (False, FULL_QUESTION)
    assert "zebra" not in ai.sent
    assert len(_saved(business_id)) == 1  # nothing new is saved


def test_another_owners_question_is_not_used(sign_up_owner, invite_member, use_ai):
    owner, business_id, _ = make_shop(sign_up_owner)
    use_ai(TwoStepAI(topic="completed_jobs"))
    _ask(owner, "zebra question")
    second = _second_owner(invite_member, owner)
    ai = RecordingAI(follow_up=True, topic="completed_jobs")
    use_ai(ai)

    assert _ask(second.client, "And last month?").json()["text"] == FULL_QUESTION
    assert "zebra" not in ai.sent
    assert len(_saved(business_id)) == 1


def test_list_is_newest_first_with_lines_from_code(sign_up_owner, use_ai, monkeypatch):
    owner, business_id, service_id = make_shop(sign_up_owner)
    assert owner.get(LIST_URL).json() == {"answers": [], "timezone": "Asia/Kolkata"}
    book(business_id, service_id, MON_10 - timedelta(days=5), "completed")
    use_ai(TwoStepAI(topic="completed_jobs", period={"kind": "last_week"}))
    _ask(owner, "How many jobs last week?")
    monkeypatch.setattr(business_service, "_now", lambda: NOW + HOUR)
    use_ai(TwoStepAI(topic="new_conversations"))
    _ask(owner, "कितनी नई चैट?")

    response = owner.get(LIST_URL)

    assert response.status_code == 200, response.text
    newest, oldest = response.json()["answers"]
    assert (newest["language"], newest["about"]) == ("hi", "नई चैट · अब तक का कुल")
    assert datetime.fromisoformat(newest["asked_at"]) == NOW + HOUR
    assert oldest == {
        "saved_answer_id": str(_saved(business_id)[0].id),
        "asked_at": oldest["asked_at"],
        "language": "en",
        "about": "Finished jobs · Last week (23 Nov 2026 – 29 Nov 2026)",
        "result": "Finished jobs: 1. Value of finished jobs: ₹499.",  # not the AI's "You finished 1 job."
    }


def test_opened_answer_keeps_the_old_numbers(sign_up_owner, use_ai, monkeypatch):
    owner, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "completed")
    use_ai(TwoStepAI(topic="completed_jobs"))
    answer = _ask(owner, "Did 98765 43210 get a job?").json()
    book(business_id, service_id, MON_10 + HOUR, "completed")
    monkeypatch.setattr(business_service, "_now", lambda: NOW + HOUR)
    [row] = _saved(business_id)

    opened = owner.get(f"{LIST_URL}/{row.id}").json()

    assert opened["answer"] == answer  # also the AI's words
    assert opened["answer"]["text"].startswith("Finished jobs: 1.")
    assert (opened["saved_answer_id"], opened["question"]) == (str(row.id), "Did ******3210 get a job?")
    assert datetime.fromisoformat(opened["asked_at"]) == NOW
    assert opened["timezone"] == "Asia/Kolkata"


class NoFormAI(TwoStepAI):
    """Writes the words, but breaks when it is asked to fill in the form."""

    def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
        if tools:
            raise AssertionError("ask again must not ask the AI what to count")
        return super().reply(system, turns, timeout_seconds, tools, steps, may_call_tools)


def test_ask_again_counts_the_current_week(sign_up_owner, use_ai, monkeypatch):
    owner, business_id, service_id = make_shop(sign_up_owner)
    for days in (0, 7, 8):  # one job this week, two jobs next week
        book(business_id, service_id, MON_10 + timedelta(days=days), "completed")
    use_ai(TwoStepAI(topic="completed_jobs", period={"kind": "this_week"}))
    _ask(owner, "How many jobs this week?")
    [old] = _saved(business_id)
    next_week = NOW + timedelta(days=7)
    monkeypatch.setattr(business_service, "_now", lambda: next_week)
    held = []
    use_ai(NoFormAI("You finished 2 jobs.", before_words=lambda _: held.append(get_engine().pool.checkedout())))

    response = _ask_again(owner, old.id)

    assert response.status_code == 200, response.text
    again = response.json()
    assert again["answer"]["parts"][0]["period"] == "This week (7 Dec 2026 – 13 Dec 2026, not finished yet)"
    assert again["answer"]["text"].startswith("Finished jobs: 2.")
    assert again["answer"]["words"] == "You finished 2 jobs."
    assert held == [0]  # no database connection waits for the AI
    first, second = _saved(business_id)
    assert (first.id, first.asked_at, first.result, first.words) == (old.id, old.asked_at, old.result, old.words)
    assert again["saved_answer_id"] == str(second.id)
    assert (second.asked_at, second.question, second.request) == (next_week, old.question, old.request)
    assert owner.get(f"{LIST_URL}/{second.id}").json() == again  # what is shown now is what is saved


@pytest.mark.parametrize("why", ["ai_failed", "not_configured"])
def test_ask_again_without_ai_gives_the_plain_result(sign_up_owner, use_ai, monkeypatch, why):
    owner, business_id, _ = make_shop(sign_up_owner)
    _save(business_id, question="कितने काम हुए?")
    [old] = _saved(business_id)

    def no_ai(*_):
        raise AIFailed("error") if why == "ai_failed" else AIConfigError("no key")

    if why == "ai_failed":
        use_ai(NoFormAI(before_words=no_ai))
    else:
        monkeypatch.setattr(service, "get_ai", no_ai)

    response = _ask_again(owner, old.id)

    assert response.status_code == 200, response.text
    answer = response.json()["answer"]
    assert (answer["answered"], answer["words"]) == (True, None)
    assert answer["language"] == "hi"  # the language of the old question
    assert len(_saved(business_id)) == 2


def test_ask_again_counts_in_the_rate_limit(sign_up_owner, use_ai):
    owner, business_id, _ = make_shop(sign_up_owner)
    use_ai(TwoStepAI(topic="new_conversations"))
    assert _ask(owner).status_code == 200  # the first of the 10
    [row] = _saved(business_id)
    for _ in range(service.ASK_LIMIT - 1):
        assert _ask_again(owner, row.id).status_code == 200
    assert _ask_again(owner, row.id).status_code == 429
    assert len(_saved(business_id)) == service.ASK_LIMIT


@pytest.mark.parametrize("role", ["staff", "technician"])
def test_staff_and_technician_get_403(sign_up_owner, invite_member, use_ai, role):
    owner, business_id, _ = make_shop(sign_up_owner)
    _save(business_id)
    [row] = _saved(business_id)
    member = invite_member(owner, [role]).client
    use_ai(NoFormAI())
    assert member.get(LIST_URL).status_code == 403
    assert member.get(f"{LIST_URL}/{row.id}").status_code == 403
    assert _ask_again(member, row.id).status_code == 403
    assert len(_saved(business_id)) == 1


def test_a_missing_answer_is_404(sign_up_owner, use_ai):
    # It can be gone: another question pushed it out of the newest 100.
    owner, _, _ = make_shop(sign_up_owner)
    use_ai(NoFormAI())
    assert_not_found(owner.get(f"{LIST_URL}/{uuid.uuid7()}"))
    assert_not_found(_ask_again(owner, uuid.uuid7()))


def test_ask_again_belongs_to_the_owner_who_tapped(sign_up_owner, invite_member, use_ai):
    owner, business_id, _ = make_shop(sign_up_owner)
    _save(business_id, question="zebra")
    [old] = _saved(business_id)
    second = _second_owner(invite_member, owner)
    use_ai(NoFormAI())

    assert _ask_again(second.client, old.id).status_code == 200

    assert [row.membership_id for row in _saved(business_id)] == [old.membership_id, second.membership_id]
    # So this Owner's next follow-up starts from it.
    ai = RecordingAI(follow_up=True, topic="completed_jobs")
    use_ai(ai)
    assert _ask(second.client, "And last month?").json()["answered"] is True
    assert "zebra" in ai.sent


def test_a_second_owner_sees_the_same_list(sign_up_owner, invite_member, use_ai):
    owner, _, _ = make_shop(sign_up_owner)
    use_ai(TwoStepAI(topic="completed_jobs"))
    _ask(owner)
    second = _second_owner(invite_member, owner)
    answers = owner.get(LIST_URL).json()
    assert len(answers["answers"]) == 1
    assert second.client.get(LIST_URL).json() == answers
