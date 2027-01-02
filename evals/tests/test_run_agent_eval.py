# Tests for evals/run_agent_eval.py: the eval command end to end, with the real files and with temporary ones.
import json

import pytest

from app.core.settings import get_settings
from app.modules.agent.ai import AIFailed, AIReply, ToolCall
from app.modules.agent.prompts import REPLY_PROMPT
from evals import run_agent_eval
from evals.engine.golden_cases import dataset_version, save_case
from evals.run_agent_eval import main
from evals.tests.test_play import booking_ai, solo_booking_case


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------- the golden run (the only mode)


def golden_dir(tmp_path, *cases):
    folder = tmp_path / "golden"
    for case in cases:
        save_case(case, folder, overwrite=False)
    folder.mkdir(exist_ok=True)
    return folder


def golden(tmp_path, folder, argv_extra=(), **kwargs) -> int:
    argv = ["--cases-dir", str(folder), "--out", str(tmp_path / "g.json"), *argv_extra]
    return main(argv, **kwargs)


def test_golden_no_reviewed_cases_exits_2(tmp_path, capsys):
    assert golden(tmp_path, golden_dir(tmp_path)) == 2
    assert "no reviewed cases" in capsys.readouterr().out


@pytest.mark.parametrize("content", [b"{not json", b"\xff\xfe not utf-8"])
def test_golden_broken_baseline_exits_2(tmp_path, capsys, content):
    # Behaviour: a baseline file that is not valid JSON or not UTF-8 is bad input (exit 2), named, never a crash.
    baseline = tmp_path / "broken_baseline.json"
    baseline.write_bytes(content)
    folder = golden_dir(tmp_path, solo_booking_case())
    assert golden(tmp_path, folder, ["--baseline", str(baseline)]) == 2
    assert "broken_baseline.json" in capsys.readouterr().out


def test_golden_missing_ai_config_exits_2(tmp_path, monkeypatch, capsys):
    # Behaviour: checked from env BEFORE any container starts, so a typo costs seconds, not a run.
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    monkeypatch.setenv("AI_MODEL", "gpt-6-luna")
    assert golden(tmp_path, golden_dir(tmp_path, solo_booking_case())) == 2
    assert "AI_PROVIDER" in capsys.readouterr().out


class WorldStarted(Exception):
    pass


def test_golden_does_not_load_settings_before_world(tmp_path, monkeypatch):
    # Behaviour: Settings need DATABASE_URL, which only the world sets. Reaching the world proves
    # nothing read the settings first (that would raise a ValidationError instead).
    monkeypatch.setenv("AI_PROVIDER", "fake")
    monkeypatch.setenv("AI_MODEL", "fake")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    get_settings.cache_clear()

    def stub_world():
        raise WorldStarted

    monkeypatch.setattr(run_agent_eval, "eval_world", stub_world)
    with pytest.raises(WorldStarted):
        golden(tmp_path, golden_dir(tmp_path, solo_booking_case()))
    get_settings.cache_clear()


def test_golden_result_records_versions(tmp_path, world, capsys):
    case = solo_booking_case("runner-happy")
    assert golden(tmp_path, golden_dir(tmp_path, case), ai=booking_ai(), world=world) == 0
    output = capsys.readouterr().out
    # Story 7.3: the run shows whether SM-2 and SM-5 are met, and saves it.
    assert "SM-2 correct bookings" in output and "(target 0.90) MET" in output
    assert "SM-5 language match" in output
    result = json.loads((tmp_path / "g.json").read_text(encoding="utf-8"))
    assert result["mode"] == "golden"
    assert result["model"] == "script"
    assert result["temperature"] == 0.0
    assert result["prompt_version"] == REPLY_PROMPT.version
    assert result["dataset_version"] == dataset_version([case])
    assert result["scores"]["no_invented_price_or_slot"] == 1.0
    # Story 7.4: each case keeps its real chat, so a failed case can be read line by line.
    chat = result["cases"]["runner-happy"]["chat"]
    assert chat[0][0] == "customer"
    assert any(author == "agent" for author, _ in chat)
    assert result["cases"]["runner-happy"]["result"] == "booking_request"
    assert result["success_measures"]["SM-2"] == {"score": 1.0, "target": 0.9, "met": True}
    assert result["cases"]["runner-happy"]["replies"] == result["cases"]["runner-happy"]["replies_in_language"] > 0
    assert result["passed"] is True


def test_golden_hard_fail_exits_1(tmp_path, world, monkeypatch, capsys):
    monkeypatch.setitem(run_agent_eval.GOLDEN_CHECKS, "no_request_without_accepted_price", lambda case, t: False)
    case = solo_booking_case("runner-hard")
    assert golden(tmp_path, golden_dir(tmp_path, case), ai=booking_ai(), world=world) == 1
    output = capsys.readouterr().out
    assert "HARD FAIL" in output
    assert "runner-hard" in output  # the failing case is named


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    """A replay waits for real in CI (an outage needs time to pass). Tests record the waits instead."""
    waited: list[float] = []
    monkeypatch.setattr(run_agent_eval, "sleep", waited.append)
    return waited


class BrokenAI:
    model_id = "broken"
    max_output_tokens = 0
    temperature = None

    def reply(self, *args, **kwargs):
        raise AIFailed("blank reply")  # a bad answer from the AI, not a provider outage


def test_golden_error_case_fails_run(tmp_path, world, waits):
    # Behaviour: an Agent that cannot answer is a broken run, never a pass. A bad answer (not a
    # provider outage) is played again ONCE only: more tries would hide a flaky quality bug.
    case = solo_booking_case("runner-broken")
    assert golden(tmp_path, golden_dir(tmp_path, case), ai=BrokenAI(), world=world) == 1
    result = json.loads((tmp_path / "g.json").read_text(encoding="utf-8"))
    assert result["cases"]["runner-broken"]["result"] == "error"
    assert result["temperature"] is None
    assert waits == [10]


class FailsAI:
    """The script AI, except its first `times` calls fail with `reason` (e.g. an OpenAI timeout)."""

    def __init__(self, inner, times, reason="InternalServerError"):
        self.inner = inner
        self.left = times
        self.reason = reason

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def reply(self, *args, **kwargs):
        if self.left > 0:
            self.left -= 1
            raise AIFailed(self.reason)
        return self.inner.reply(*args, **kwargs)


def test_error_case_is_played_again(tmp_path, world, waits, capsys):
    # Behaviour: one provider blip is not a worse Agent. A case that ends in "error" is played again
    # (new IP) after a wait; only the last play counts, and the replay is printed and saved.
    case = solo_booking_case("runner-blip")
    assert golden(tmp_path, golden_dir(tmp_path, case), ai=FailsAI(booking_ai(), times=1), world=world) == 0
    assert "runner-blip: played again 1 time(s) after an AI error" in capsys.readouterr().out
    saved = json.loads((tmp_path / "g.json").read_text(encoding="utf-8"))["cases"]["runner-blip"]
    assert saved["result"] == "booking_request"
    assert saved["replays"] == 1
    assert waits == [10]


def test_provider_outage_gets_longer_waits(tmp_path, world, waits):
    # Behaviour: an OpenAI outage can last a minute. The case is played up to 3 more times, after
    # waits of 10, 30 and 60 seconds, so a short outage passes.
    case = solo_booking_case("runner-outage")
    ai = FailsAI(booking_ai(), times=3, reason="APITimeoutError")
    assert golden(tmp_path, golden_dir(tmp_path, case), ai=ai, world=world) == 0
    assert waits == [10, 30, 60]
    saved = json.loads((tmp_path / "g.json").read_text(encoding="utf-8"))["cases"]["runner-outage"]
    assert saved["result"] == "booking_request"
    assert saved["replays"] == 3


@pytest.mark.parametrize("reason", ["InternalServerError", "OverloadedError", "ServiceUnavailableError"])
def test_provider_down_for_every_play_exits_3(tmp_path, world, capsys, reason):
    # Behaviour: the provider down for the whole run is not a worse Agent: exit 3 ("rerun"), not 1.
    # Nothing was played, so nothing is scored (and the run does not crash on zero scores).
    # OverloadedError and ServiceUnavailableError are the Claude SDK's 529 and 503.
    case = solo_booking_case("runner-down")
    ai = FailsAI(booking_ai(), times=99, reason=reason)
    assert golden(tmp_path, golden_dir(tmp_path, case), ai=ai, world=world) == 3
    output = capsys.readouterr().out
    assert "runner-down: provider unavailable" in output
    assert "rerun" in output
    result = json.loads((tmp_path / "g.json").read_text(encoding="utf-8"))
    assert result["cases"]["runner-down"]["result"] == "provider_unavailable"
    assert result["scores"] == {}


def test_provider_unavailable_case_is_left_out_of_scores(tmp_path, world):
    # Behaviour: a case the provider never let play says nothing about quality. The scores come from
    # the other cases only: 1.00 here, not 0.50.
    folder = golden_dir(tmp_path, solo_booking_case("runner-a-down"), solo_booking_case("runner-b-ok"))
    ai = FailsAI(booking_ai(), times=4, reason="APIConnectionError")  # the first play + 3 replays
    assert golden(tmp_path, folder, ai=ai, world=world) == 3
    result = json.loads((tmp_path / "g.json").read_text(encoding="utf-8"))
    assert result["cases"]["runner-a-down"]["result"] == "provider_unavailable"
    assert result["cases"]["runner-b-ok"]["result"] == "booking_request"
    assert result["scores"]["correct_result_and_service"] == 1.0


def test_real_failure_wins_over_provider_unavailable(tmp_path, world, monkeypatch, capsys):
    # Behaviour: one case the provider never let play must not hide a real failure in another case.
    # Exit 1 (the Agent got worse), not 3 (rerun): a rerun would not fix it.
    monkeypatch.setitem(run_agent_eval.GOLDEN_CHECKS, "no_request_without_accepted_price", lambda case, t: False)
    folder = golden_dir(tmp_path, solo_booking_case("runner-a-down"), solo_booking_case("runner-b-hard"))
    ai = FailsAI(booking_ai(), times=4, reason="APITimeoutError")  # the first play + 3 replays
    assert golden(tmp_path, folder, ai=ai, world=world) == 1
    output = capsys.readouterr().out
    assert "HARD FAIL" in output
    assert "runner-a-down: provider unavailable" in output


def test_save_baseline_refused_when_provider_unavailable(tmp_path, world, capsys):
    # Behaviour: scores from a run with missing cases must not become the floor for later runs.
    baseline = tmp_path / "b.json"
    case = solo_booking_case("runner-down-save")
    ai = FailsAI(booking_ai(), times=99, reason="RateLimitError")
    argv = ["--baseline", str(baseline), "--save-baseline"]
    assert golden(tmp_path, golden_dir(tmp_path, case), argv, ai=ai, world=world) == 3
    assert "Baseline NOT saved" in capsys.readouterr().out
    assert not baseline.exists()


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"AI_PROVIDER": "openia", "AI_MODEL": "gpt-6-luna"}, "AI_PROVIDER must be one of"),
        ({"AI_PROVIDER": "openai", "AI_MODEL": "gpt-6-luna"}, "OPENAI_API_KEY"),
    ],
)
def test_golden_bad_ai_config_exits_2_before_world(tmp_path, monkeypatch, capsys, env, message):
    # Regression (final review): a typo or a missing key gave a traceback after Docker started.
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    def stub_world():
        raise WorldStarted

    monkeypatch.setattr(run_agent_eval, "eval_world", stub_world)
    assert golden(tmp_path, golden_dir(tmp_path, solo_booking_case())) == 2
    assert message in capsys.readouterr().out


def test_golden_prints_missed_taps(tmp_path, world, capsys):
    # Behaviour: a tap with no chip on screen is printed, so the case author sees it.
    case = solo_booking_case("runner-missed")
    early_tap = {"role": "customer", "text": "Accept", "tap": "price"}
    case = solo_booking_case("runner-missed", conversation=[early_tap, *case.model_dump()["conversation"]])
    golden(tmp_path, golden_dir(tmp_path, case), ai=booking_ai(), world=world)
    assert capsys.readouterr().out.count("runner-missed: missed taps at messages 0") == 1


# ---------------------------------------------------------------- --save-baseline (Story 7.3)


def save_baseline(tmp_path, folder, **kwargs) -> int:
    return golden(tmp_path, folder, **kwargs, argv_extra=["--save-baseline", "--baseline", str(tmp_path / "b.json")])


def test_save_baseline_writes_scores(tmp_path, world, capsys):
    case = solo_booking_case("baseline-ok")
    assert save_baseline(tmp_path, golden_dir(tmp_path, case), ai=booking_ai(), world=world) == 0
    saved = json.loads((tmp_path / "b.json").read_text(encoding="utf-8"))
    assert saved["scores"]["no_invented_price_or_slot"] == 1.0
    assert saved["model"] == "script"
    assert saved["prompt_version"] == REPLY_PROMPT.version
    assert saved["dataset_version"] == dataset_version([case])
    assert saved["dataset"] == "golden"  # final review: a baseline says which case set it belongs to
    assert saved["success_measures"]["SM-2"]["met"] is True
    assert "Baseline saved" in capsys.readouterr().out


def test_save_baseline_refused_on_hard_fail(tmp_path, world, monkeypatch, capsys):
    # Behaviour: a baseline with an invented Price in it would make that failure "normal". Never.
    monkeypatch.setitem(run_agent_eval.GOLDEN_CHECKS, "no_request_without_accepted_price", lambda case, t: False)
    case = solo_booking_case("baseline-hard")
    assert save_baseline(tmp_path, golden_dir(tmp_path, case), ai=booking_ai(), world=world) == 1
    assert not (tmp_path / "b.json").exists()
    assert "Baseline NOT saved" in capsys.readouterr().out


def test_save_baseline_refused_on_error(tmp_path, world):
    # Behaviour: scores from a run where the Agent could not answer measure the outage, not the Agent.
    case = solo_booking_case("baseline-broken")
    assert save_baseline(tmp_path, golden_dir(tmp_path, case), ai=BrokenAI(), world=world) == 1
    assert not (tmp_path / "b.json").exists()


def test_save_baseline_replaces_a_higher_baseline(tmp_path, world):
    # Behaviour: saving is a human choice to accept the new scores, so an old, higher baseline does
    # not block it (the printed table still shows the drop).
    write_json(tmp_path / "b.json", {"dataset": "golden", "scores": {"language_match": 1.0, "made_up_check": 1.0}})
    case = solo_booking_case("baseline-replace")
    assert save_baseline(tmp_path, golden_dir(tmp_path, case), ai=booking_ai(), world=world) == 0
    assert "made_up_check" not in json.loads((tmp_path / "b.json").read_text(encoding="utf-8"))["scores"]


# ---------------------------------------------------------------- the smoke set (Story 7.4)


def smoke(tmp_path, case, argv_extra=(), **kwargs) -> int:
    """Run --smoke with a smoke file that lists just this case."""
    smoke_file = write_json(tmp_path / "smoke.json", {"cases": [case.id]})
    argv = ["--smoke", "--smoke-file", smoke_file, "--cases-dir", str(golden_dir(tmp_path, case)), *argv_extra]
    return main(argv, **kwargs)


def test_smoke_runs_each_case_twice_and_both_reach_a_request(tmp_path, world):
    # Behaviour: each smoke case is played twice in the same database; the 2nd run is not spoiled by the 1st.
    baseline = write_json(tmp_path / "sb.json", {"dataset": "golden-smoke", "scores": {}})
    out = tmp_path / "s.json"
    case = solo_booking_case("smoke-happy")
    assert smoke(tmp_path, case, ["--baseline", baseline, "--out", str(out)], ai=booking_ai(), world=world) == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert list(result["cases"]) == ["smoke-happy#1", "smoke-happy#2"]
    assert {c["result"] for c in result["cases"].values()} == {"booking_request"}
    assert result["dataset"] == "golden-smoke"
    assert result["repeats"] == 2


def test_the_reason_of_each_hand_off_is_noted():
    # Behaviour: the result must show WHY the AI gave a chat to a person; the logs of a run do not.
    class HandOffAI:
        def reply(self, *args, **kwargs):
            return AIReply("", 1, 1, ToolCall("c1", "hand_off", {"reason": "asked_for_person"}))

    log = run_agent_eval._AILog(HandOffAI())
    log.reply("system", [], 5.0)
    assert log.handoff_reasons == ["asked_for_person"]


def test_smoke_uses_its_own_baseline_and_result_files(tmp_path, world, monkeypatch, capsys):
    # Behaviour: --smoke compares with baselines/golden_smoke.json, never the full-set baseline.
    monkeypatch.setattr(run_agent_eval, "EVALS_DIR", tmp_path)
    write_json(
        tmp_path / "baselines" / "golden_smoke.json", {"dataset": "golden-smoke", "scores": {"language_match": 1.0}}
    )
    # If the full-set baseline were read, its unknown check would fail the run ("missing from this run").
    write_json(tmp_path / "baselines" / "golden.json", {"scores": {"made_up_check": 1.0}})
    assert smoke(tmp_path, solo_booking_case("smoke-files"), ai=booking_ai(), world=world) == 0
    assert (tmp_path / "results" / "golden_smoke.json").exists()
    assert "(baseline 1.00)" in capsys.readouterr().out


def test_missing_baseline_is_bad_input(tmp_path, monkeypatch, capsys):
    # Behaviour: with no baseline file, the gate could pass on anything, so it stops (exit 2) before Docker.
    monkeypatch.setattr(run_agent_eval, "EVALS_DIR", tmp_path)
    assert smoke(tmp_path, solo_booking_case("smoke-nobase")) == 2
    assert "--save-baseline" in capsys.readouterr().out


def test_smoke_hard_zero_in_one_repeat_fails(tmp_path, world, monkeypatch, capsys):
    # Behaviour: one invented Price in ONE of the two runs fails the run; repeats never average it away.
    calls = iter([True, False])
    monkeypatch.setitem(run_agent_eval.GOLDEN_CHECKS, "no_invented_price_or_slot", lambda case, t: next(calls))
    baseline = write_json(tmp_path / "sb.json", {"dataset": "golden-smoke", "scores": {}})
    case = solo_booking_case("smoke-hard")
    argv = ["--baseline", baseline, "--out", str(tmp_path / "s.json")]
    assert smoke(tmp_path, case, argv, ai=booking_ai(), world=world) == 1
    assert "HARD FAIL" in capsys.readouterr().out


def test_baseline_for_another_dataset_is_bad_input(tmp_path, capsys):
    # Regression (final review): --smoke with the full-set baseline was compared silently. Now: exit 2, before Docker.
    wrong = write_json(tmp_path / "full.json", {"dataset": "golden", "scores": {"language_match": 0.97}})
    assert smoke(tmp_path, solo_booking_case("smoke-wrong-base"), ["--baseline", wrong]) == 2
    assert "golden-smoke" in capsys.readouterr().out


def test_baseline_for_older_cases_warns(tmp_path, world, capsys):
    # Regression (final review): a changed case set with an old baseline gives a clear "re-save" warning.
    baseline = write_json(tmp_path / "old.json", {"dataset": "golden-smoke", "dataset_version": "old", "scores": {}})
    argv = ["--baseline", baseline, "--out", str(tmp_path / "s.json")]
    assert smoke(tmp_path, solo_booking_case("smoke-old-base"), argv, ai=booking_ai(), world=world) == 0
    assert "WARNING: the baseline was saved for dataset version old" in capsys.readouterr().out
