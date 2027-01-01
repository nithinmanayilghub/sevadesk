# Tests for evals/assistant_eval.py (Story 10.1): the exam for the Owner Assistant.
# The AI is a scripted one, so no test needs a network or money. `world` is a real test database.
import json
import re

import pytest

from app.modules.agent.ai import AIFailed, AIReply, ToolCall
from evals import assistant_eval
from evals.assistant_eval import DATASET, load_cases, main
from evals.eval_world import World


def form_for(case, system: str) -> dict:
    """The form a perfect AI fills in for this case. The Service id comes from the prompt's list."""
    want = case.expect
    if want is None:
        return {"topic": "cannot_answer"}
    form = {"topic": want.topic}
    if want.service:
        form["service_id"] = re.search(rf"^- (\S+): {re.escape(want.service)}$", system, re.MULTILINE).group(1)
    if want.status:
        form["status"] = want.status
    if want.split_by:
        form["split_by"] = want.split_by
    for field, dates in (("period", want.dates), ("compare_to", want.compare_dates)):
        if dates:
            form[field] = {"kind": "dates", "start_date": str(dates[0]), "end_date": str(dates[1])}
    return form


class PerfectAI:
    """Answers every question of the dataset right. `wrong` changes one case's form; `fail` lists,
    per case id, how many times the AI fails first. Both are about the form: the second call, which
    offers no tool, always gets a right text, copied from the facts in its prompt."""

    model_id = "script"
    max_output_tokens = 0
    temperature = 0.0

    def __init__(self, wrong: dict[str, dict] | None = None, fail: dict[str, int] | None = None):
        self.cases = {case.question: case for case in load_cases(DATASET)}
        self.wrong = wrong or {}
        self.fail = dict(fail or {})
        self.asked: list[str] = []

    def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True) -> AIReply:
        if not tools:
            return AIReply(re.search(r"^Period: .*\n(.+)$", system, re.MULTILINE).group(1), 0, 0)
        case = self.cases[turns[-1].text]
        self.asked.append(case.id)
        if self.fail.get(case.id, 0) > 0:
            self.fail[case.id] -= 1
            raise AIFailed("APITimeoutError")
        form = {**form_for(case, system), **self.wrong.get(case.id, {})}
        return AIReply("", 0, 0, tool_call=ToolCall("1", "make_report", form))


@pytest.fixture(autouse=True)
def no_waits(monkeypatch):
    monkeypatch.setattr(assistant_eval, "sleep", lambda seconds: None)


def run(tmp_path, ai, world: World, *extra: str) -> tuple[int, dict]:
    out = tmp_path / "assistant.json"
    code = main(["--out", str(out), *extra], ai=ai, world=world)
    return code, json.loads(out.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- the dataset


def test_dataset_has_15_cases_and_about_half_hindi():
    cases = load_cases(DATASET)
    assert len(cases) == 15
    assert [case.language for case in cases].count("en") == 8
    assert sum(1 for case in cases if re.search(r"[\u0900-\u097f]", case.question)) >= 3


def test_dataset_covers_every_kind_of_question():
    wants = [case.expect for case in load_cases(DATASET)]
    answers = [want for want in wants if want is not None]
    assert len(wants) - len(answers) == 2  # two questions that we cannot answer
    assert {want.topic for want in answers} == {
        "completed_jobs",
        "bookings_by_status",
        "new_conversations",
        "waiting_requests",
    }
    assert {want.split_by for want in answers} == {None, "service", "technician"}
    assert any(want.service for want in answers)
    assert any(want.status for want in answers)
    assert sum(1 for want in answers if want.compare_dates) == 2
    assert any(want.dates is None and want.topic == "completed_jobs" for want in answers)  # all time


# ---------------------------------------------------------------- the run


def test_perfect_ai_passes_so_the_expected_numbers_match_the_seeded_jobs(world, tmp_path, capsys):
    # Behaviour: with the right form for every question, code counts exactly the numbers in the file.
    code, result = run(tmp_path, PerfectAI(), world)
    assert code == 0, capsys.readouterr().out
    assert result["passed"] is True
    assert len(result["cases"]) == 15


def test_a_wrong_period_fails_and_names_the_case_and_the_field(world, tmp_path, capsys):
    ai = PerfectAI(wrong={"en-jobs-this-week": {"period": {"kind": "last_week"}}})
    code, result = run(tmp_path, ai, world)
    assert code == 1
    line = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("en-jobs-this-week"))
    assert "dates" in line and "2026-11-23" in line
    assert result["passed"] is False
    assert ai.asked.count("en-jobs-this-week") == 1  # a wrong answer is never tried again


@pytest.mark.parametrize(
    ("case_id", "change"),
    [
        ("en-compare-months", {"compare_value_paise": 1}),
        ("hi-top-service", {"lines": {"Tap repair": [3, 1]}}),
    ],
)
def test_every_number_is_compared(case_id, change):
    # Behaviour: a wrong value in the second period, or in one line of a split, is a difference too.
    want = next(case.expect for case in load_cases(DATASET) if case.id == case_id)
    got = assistant_eval.Answer.model_validate({**want.model_dump(), **change})
    assert len(assistant_eval.differences(want, got)) == 1


def test_a_wrong_split_fails(world, tmp_path):
    # Behaviour: every field counts, also when the total is right.
    ai = PerfectAI(wrong={"en-jobs-this-week": {"split_by": "service"}})
    assert run(tmp_path, ai, world)[0] == 1


def test_counting_all_bookings_instead_of_one_status_fails(world, tmp_path):
    # Regression (review of story 10.1): the exam passed "all Bookings" for "how many were cancelled?".
    ai = PerfectAI(wrong={"hinglish-compare-weeks": {"status": None}})
    assert run(tmp_path, ai, world)[0] == 1


def test_an_answer_to_a_question_we_cannot_answer_fails(world, tmp_path):
    ai = PerfectAI(wrong={"en-forecast": {"topic": "completed_jobs"}})
    assert run(tmp_path, ai, world)[0] == 1


def test_no_answer_to_a_question_we_can_answer_fails(world, tmp_path):
    ai = PerfectAI(wrong={"en-jobs-this-week": {"topic": "cannot_answer"}})
    assert run(tmp_path, ai, world)[0] == 1


def test_one_ai_failure_is_tried_again(world, tmp_path):
    ai = PerfectAI(fail={"en-jobs-this-week": 1})
    assert run(tmp_path, ai, world)[0] == 0
    assert ai.asked.count("en-jobs-this-week") == 2


def test_an_ai_that_is_down_exits_3_and_stops(world, tmp_path, capsys):
    # Behaviour: "the AI was down" is not "the AI got worse". The first case that uses up its tries
    # ends the run, so an outage does not hold the CI job for 15 cases x 100 seconds.
    ai = PerfectAI(fail={"en-jobs-this-week": 99})
    code, result = run(tmp_path, ai, world)
    assert code == 3
    assert ai.asked[-4:] == ["en-jobs-this-week"] * 4  # one try and three more
    assert result["passed"] is False
    assert "rerun" in capsys.readouterr().out


def test_a_wrong_answer_wins_over_an_outage(world, tmp_path):
    first, second = [case.id for case in load_cases(DATASET)][:2]
    ai = PerfectAI(wrong={first: {"topic": "cannot_answer"}}, fail={second: 99})
    assert run(tmp_path, ai, world)[0] == 1


# ---------------------------------------------------------------- bad input: stops before Docker


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[]",
        '[{"id": "a", "language": "en", "question": "Hi?"}]',  # no "expect": a typo must not mean "cannot answer"
        '[{"id": "a", "language": "en", "question": "Hi?", "expect": null, "extra": 1}]',
        '[{"id": "a", "language": "en", "question": "Hi?", "expect": null},'
        ' {"id": "a", "language": "en", "question": "Ho?", "expect": null}]',
    ],
)
def test_a_broken_dataset_exits_2(tmp_path, capsys, content):
    path = tmp_path / "broken.json"
    path.write_text(content, encoding="utf-8")
    assert main(["--cases", str(path)], ai=PerfectAI()) == 2
    assert "broken.json" in capsys.readouterr().out


def test_a_missing_dataset_exits_2(tmp_path):
    assert main(["--cases", str(tmp_path / "none.json")], ai=PerfectAI()) == 2


def test_missing_ai_settings_exit_2(monkeypatch, capsys):
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    assert main([]) == 2
    assert "AI_PROVIDER" in capsys.readouterr().out
