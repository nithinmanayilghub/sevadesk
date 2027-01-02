# The exam for the Owner Assistant (Stories 10.1 and 10.2, FR-35 to FR-37).
# Run from the repo root:  uv run --project backend python -m evals.run_assistant_eval
#
#   question -> the real AI fills in the form -> our code counts -> compare with the expected answer
#                                              -> the AI writes it in words -> check each number in the text
#
# The AI only chooses WHAT to count, so one wrong field gives a wrong number that looks right. That
# is why every field must match exactly, and one wrong case fails the run: no score, no baseline.
#
# The app saves every answer, and it offers the newest one to a follow-up ("And this month?"). So the
# order of the cases matters: a follow-up comes right after its question. Every other case has an older
# question before it too, and must take nothing from it.
#
# The text may be missing: the app shows no text that fails its own check. But a text that is there
# must be right, and at least half of the answers must have one.
#
# The numbers can be exact because nothing moves: the clock stands still (NOW), and each run makes
# its own fresh Business with the same jobs and chats (BOOKINGS, CHATS).
#
# Exit codes, the same as evals/run_agent_eval.py: 0 = pass, 1 = a wrong answer, 2 = bad input,
# 3 = the AI was not available (run it again).
# It needs Docker and AI_PROVIDER / AI_MODEL (and the provider's key) in the env.
import argparse
import dataclasses
import json
import logging
import re
import secrets
import uuid
from collections.abc import Iterable
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from pathlib import Path
from time import sleep
from typing import Literal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.masking import hide_phones
from app.core.telemetry import setup_logging
from app.core.tenancy import tenant_scope
from app.modules.accounts import service as accounts_service
from app.modules.accounts.schemas import Actor
from app.modules.agent.ai import AIConfigError, AIModel, get_ai
from app.modules.agent.metered import NoAIReply
from app.modules.assistant import service as assistant_service
from app.modules.assistant.in_words import WORDS_PROMPT
from app.modules.assistant.request import DateRange, Split, Topic
from app.modules.assistant.service import Worked
from app.modules.assistant.understand import ASK_PROMPT, Refusal
from app.modules.bookings.models import Booking
from app.modules.bookings.schemas import BookingState
from app.modules.business import service as business_service
from app.modules.demo.data import TEAM
from app.modules.demo.seed import SeededBusiness, seed_business
from app.modules.inbox.models import Conversation, Customer, VisitorToken
from evals.engine.world import World, eval_world
from evals.run_agent_eval import EVALS_DIR, REPLAY_WAITS, BadInput, _ai_env_problem, load_json

DATASET = EVALS_DIR / "datasets" / "assistant.json"

INDIA = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=INDIA)  # a Wednesday. This week = Mon 30 Nov to Sun 6 Dec.

TAP, FAN, BATH = "Tap repair", "Fan installation", "Bathroom deep cleaning"

# (first moment on the India clock, Service, state, Technician). "overdue" is a request that nobody
# answered in time: it counts as expired, so it must not count as waiting.
BOOKINGS: tuple[tuple[str, str, str, str | None], ...] = (
    ("2026-10-14 10:00", TAP, "completed", "tech1"),
    ("2026-10-20 10:00", BATH, "completed", "tech2"),
    ("2026-11-05 10:00", FAN, "completed", "tech1"),
    ("2026-11-12 10:00", FAN, "completed", "tech2"),
    ("2026-11-15 10:00", TAP, "completed", "tech1"),
    ("2026-11-15 13:00", BATH, "cancelled", "tech2"),
    ("2026-11-24 10:00", TAP, "completed", "tech1"),
    ("2026-11-25 10:00", FAN, "completed", "tech1"),
    ("2026-11-26 10:00", BATH, "completed", "tech2"),
    ("2026-11-27 10:00", TAP, "cancelled", "tech1"),
    ("2026-11-28 10:00", FAN, "overdue", None),
    ("2026-11-30 10:00", TAP, "completed", "tech1"),
    # 00:30 in India is still 30 November in UTC: it must count as December.
    ("2026-12-01 00:30", FAN, "completed", "tech2"),
    ("2026-12-01 13:00", TAP, "declined", None),
    ("2026-12-02 10:00", TAP, "completed", "tech1"),
    ("2026-12-03 10:00", TAP, "confirmed", "tech1"),
    ("2026-12-03 13:00", BATH, "confirmed", "tech2"),
    ("2026-12-04 10:00", FAN, "requested", None),
    ("2026-12-05 10:00", TAP, "requested", None),
    ("2026-12-08 10:00", FAN, "confirmed", "tech1"),
)
# When each chat started.
CHATS = (
    "2026-11-10 09:00",
    "2026-11-24 09:00",
    "2026-11-24 15:00",
    "2026-11-26 09:00",
    "2026-12-01 09:00",
    "2026-12-01 15:00",
    "2026-12-02 09:00",
)


# ---------------------------------------------------------------- the cases


class Answer(BaseModel):
    """What one question must give. The expected answer and the real one have the same shape, so
    comparing them is comparing fields. Dates, not period words: "last month" and "November 2026"
    are the same days, so both are right."""

    model_config = ConfigDict(extra="forbid")

    topic: Topic
    status: BookingState | None  # count only this status
    service: str | None  # the Service filter, by name
    split_by: Split | None
    dates: tuple[date, date] | None  # None = all time (waiting requests: now)
    compare_dates: tuple[date, date] | None
    count: int  # of the first period
    compare_count: int | None  # of the second period
    value_paise: int | None
    compare_value_paise: int | None
    # The split: a Service name, or "owner" / "tech1" / "tech2" -> the count and the value.
    lines: dict[str, tuple[int, int | None]]
    # Only for bookings_by_status over all statuses: how many in each one.
    by_status: dict[BookingState, int] | None = None


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    language: Literal["en", "hi", "hinglish"]
    question: str
    after: str | None = None  # a follow-up: the id of the case just before it in the file
    expect: Answer | None  # None = "we cannot answer this". Required, so a typo never means None.


def load_cases(path: Path) -> list[Case]:
    """The checked cases. Raises BadInput: a broken file must stop before any AI call costs money."""
    try:
        cases = TypeAdapter(list[Case]).validate_python(load_json(path))
    except ValidationError as error:
        raise BadInput(f"bad case in {path}: {error}") from error
    if not cases:
        raise BadInput(f"no cases in {path}")
    if len({case.id for case in cases}) != len(cases):
        raise BadInput(f"two cases have the same id in {path}")
    for before, case in zip([None, *cases], cases, strict=False):
        if case.after is not None and (before is None or before.id != case.after):
            raise BadInput(f"{case.id} must come right after {case.after} in {path}")
    return cases


# ---------------------------------------------------------------- the Business with known jobs


@dataclasses.dataclass(frozen=True)
class Shop:
    owner: Actor
    people: dict[str, str]  # a Technician's email -> the short name in the dataset


def make_shop() -> Shop:
    """A new Business like the "team" one, with BOOKINGS and CHATS. New for each run, because other
    evals add jobs to the shared Businesses, and one more job would change the numbers here."""
    run = secrets.token_hex(4)  # an email can sign up only once
    people = {name: f"{name}.{run}@example.com" for name in ("owner", "tech1", "tech2")}
    spec = dataclasses.replace(TEAM, owner_email=people["owner"], technician_emails=(people["tech1"], people["tech2"]))
    with Session(get_engine()) as session, session.begin():
        business = seed_business(session, spec, secrets.token_urlsafe(16))
        with tenant_scope(business.business_id):
            _add_activity(session, business, people)
    return Shop(owner=business.owner, people={email: name for name, email in people.items()})


def _add_activity(session: Session, business: SeededBusiness, people: dict[str, str]) -> None:
    """Put the rows straight into the tables: the app itself never makes a job in the past."""
    business_id = business.business_id
    emails = accounts_service.member_emails(session, set(accounts_service.active_technician_ids(session)))
    member_ids = {email: member_id for member_id, email in emails.items()}
    services = {service.name: service for service in TEAM.services}

    def new_customer() -> uuid.UUID:
        customer = Customer(id=uuid.uuid7(), business_id=business_id)
        session.add(customer)
        session.flush()  # the Customer must be saved before the row that points at it
        return customer.id

    for start, service_name, state, technician in BOOKINGS:
        starts_at = _india(start)
        service = services[service_name]
        overdue = state == "overdue"
        waiting = state == "requested"
        session.add(
            Booking(
                business_id=business_id,
                customer_id=new_customer(),
                service_id=business.service_ids[service_name],
                state="requested" if overdue else state,
                starts_at=starts_at,
                ends_at=starts_at + timedelta(minutes=service.duration_minutes),
                technician_membership_id=member_ids[people[technician]] if technician else None,
                price_paise=service.price_paise,
                expires_at=NOW + timedelta(hours=1) if waiting else starts_at if overdue else None,
            )
        )
    for started in CHATS:
        visitor = VisitorToken(id=uuid.uuid7(), business_id=business_id, token_hash=secrets.token_hex(32))
        customer_id = new_customer()
        session.add(visitor)
        session.flush()
        session.add(
            Conversation(
                business_id=business_id,
                customer_id=customer_id,
                visitor_token_id=visitor.id,
                created_at=_india(started),
            )
        )


def _india(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=INDIA)


# ---------------------------------------------------------------- asking and comparing


def ask(shop: Shop, question: str, ai: AIModel) -> Worked | Refusal:
    """The app's own answer (assistant.service.work_out).

    A failed AI call is tried again after each wait. The last failure raises NoAIReply. A wrong
    answer is never tried again: a second try would hide an AI that is right only sometimes."""
    for wait in (*REPLAY_WAITS, None):
        try:
            return assistant_service.work_out(shop.owner, hide_phones(question), ai)
        except NoAIReply as error:
            # Another reason (e.g. the run's money limit) does not go away after a wait.
            if wait is None or error.reason != "ai_failed":
                raise
            sleep(wait)
    raise AssertionError("the last try returns or raises")


def _answer(shop: Shop, worked: Worked | Refusal) -> Answer | None:
    if not isinstance(worked, Worked):  # a refusal: the expected answer is then None
        return None
    report = worked.report
    first = report.results[0]
    second = report.results[1] if len(report.results) == 2 else None
    return Answer(
        topic=report.request.topic,
        status=report.request.status,
        service=report.service_name,
        split_by=report.request.split_by,
        dates=_days(first.dates),
        compare_dates=_days(second.dates) if second else None,
        count=first.count,
        compare_count=second.count if second else None,
        value_paise=first.value_paise,
        compare_value_paise=second.value_paise if second else None,
        lines={
            shop.people.get(line.label or "", line.label or "nobody"): (line.count, line.value_paise)
            for line in first.lines
        },
        by_status=first.by_status,
    )


def _days(dates: DateRange | None) -> tuple[date, date] | None:
    return (dates.first, dates.last) if dates else None


def differences(expected: Answer | None, actual: Answer | None) -> list[str]:
    """What is wrong, one text for each field. Empty = right."""
    if expected is None or actual is None:
        if expected == actual:
            return []
        return ["answered, but it must say it cannot" if expected is None else "said it cannot answer"]
    want, got = expected.model_dump(mode="json"), actual.model_dump(mode="json")
    return [f"{field}: expected {want[field]}, got {got[field]}" for field in want if want[field] != got[field]]


def text_problem(text: str, want: Answer, emails: Iterable[str]) -> str | None:
    """The first wrong thing in the AI's text, or None. want: the expected answer.

    The app has its own check (assistant/check_words.py). This one is separate on purpose: it knows
    only the expected answer, so one bug cannot hide in both."""
    for email in emails:
        text = text.replace(email, "")  # "tech1@..." has a digit that is not a number of the answer
    # "₹1,047" is 1047. int() reads Hindi digits too.
    found = [int(number.replace(",", "")) for number in re.findall(r"\d[\d,]*", text)]
    counts = {want.count, *(count for count, _ in want.lines.values()), *(want.by_status or {}).values()}
    values = {want.value_paise, *(value for _, value in want.lines.values())}
    if want.compare_count is not None:
        counts |= {want.compare_count, abs(want.count - want.compare_count)}
    if want.value_paise is not None and want.compare_value_paise is not None:
        values |= {want.compare_value_paise, abs(want.value_paise - want.compare_value_paise)}
    allowed = counts | {value // 100 for value in values if value is not None}
    for number in found:
        if number not in allowed:
            return f"{number} is not in the answer"
    if want.split_by is None and want.compare_dates is None:
        main = {want.count} if want.value_paise is None else {want.count, want.value_paise // 100}
        if not main & set(found):
            return "the answer's number is missing"
    return None


# ---------------------------------------------------------------- the command


def main(argv: list[str] | None = None, *, ai: AIModel | None = None, world: World | None = None) -> int:
    """ai, world: tests pass their own (a scripted AI, the test run's world). None = the real ones."""
    parser = argparse.ArgumentParser(description="Ask the Owner Assistant fixed questions; check every number.")
    parser.add_argument("--cases", default=DATASET, type=Path)
    parser.add_argument("--out", default=EVALS_DIR / "results" / "assistant.json", type=Path)
    args = parser.parse_args(argv)
    # Everything that can be wrong with the input, before Docker starts and before a call costs money.
    try:
        cases = load_cases(args.cases)
        problem = _ai_env_problem() if ai is None else None
        if problem:
            raise BadInput(problem)
    except BadInput as error:
        print(f"ERROR: {error}")
        return 2
    with nullcontext(world) if world is not None else eval_world():
        try:
            ai = ai or get_ai()
        except AIConfigError as error:
            print(f"ERROR: {error}")
            return 2
        shop = make_shop()
        with patch.object(business_service, "_now", lambda: NOW):
            return _run(cases, shop, ai, args.out)


def _run(cases: list[Case], shop: Shop, ai: AIModel, out: Path) -> int:
    prompts = f"{ASK_PROMPT.version}, {WORDS_PROMPT.version}"
    print(f"Owner Assistant eval: {len(cases)} questions, model {ai.model_id}, prompts {prompts}")
    results: dict[str, dict] = {}
    unavailable: str | None = None
    for case in cases:
        try:
            worked = ask(shop, case.question, ai)
        except NoAIReply as error:
            # Stop here: the next questions would wait for the same outage.
            unavailable = f"{case.id}: no answer from the AI ({error.reason})"
            break
        actual = _answer(shop, worked)
        wrong = differences(case.expect, actual)
        words = worked.answer.words if isinstance(worked, Worked) else None
        if words is not None and case.expect is not None and not wrong:
            problem = text_problem(words, case.expect, shop.people)
            wrong = [f"text: {problem}"] if problem else []
        results[case.id] = {
            "question": case.question,
            "wrong": wrong,
            "actual": actual.model_dump(mode="json") if actual else None,
            "words": words,
            "words_outcome": worked.words_outcome if isinstance(worked, Worked) else None,
        }
        print(f"{case.id}: {'WRONG: ' + '; '.join(wrong) if wrong else 'ok'}")

    failed = [case_id for case_id, result in results.items() if result["wrong"]]
    outcomes = [result["words_outcome"] for result in results.values() if result["words_outcome"]]
    with_words = outcomes.count("ok")
    print(f"{with_words} of {len(outcomes)} answers have words")
    too_few_words = False
    if with_words * 2 < len(outcomes) and not failed and unavailable is None:
        # Enough of them failed only because the AI was down: that says nothing about the prompt.
        if (with_words + outcomes.count("no_ai")) * 2 >= len(outcomes):
            unavailable = "too few answers have words: the AI did not answer"
        else:
            too_few_words = True
    passed = not failed and not too_few_words and unavailable is None
    if unavailable:
        print(unavailable)
    if failed:
        print(f"FAIL: {len(failed)} wrong of {len(results)} asked")
    elif too_few_words:
        print("FAIL: fewer than half of the answers have words")
    elif unavailable:
        print("AI NOT AVAILABLE: rerun the eval")
    else:
        print("PASS")
    # Fake questions and fake jobs only, so the file is safe to keep in a CI artifact.
    result = {
        "model": ai.model_id,
        "prompt_version": prompts,
        "cases": results,
        "unavailable": unavailable,
        "passed": passed,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    if failed or too_few_words:  # wins over 3: a wrong answer is known
        return 1
    return 3 if unavailable else 0


if __name__ == "__main__":
    # The same log format as evals/run_agent_eval.py; warnings only, because the lines above are the report.
    setup_logging()
    logging.getLogger().setLevel(logging.WARNING)
    raise SystemExit(main())
