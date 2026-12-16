# Tests for evals/runner.py: the eval command end to end, with the real files and with temporary ones.
import json

import pytest

from app.core.settings import get_settings
from app.modules.agent.ai import AIFailed
from app.modules.agent.prompts import REPLY_PROMPT
from evals import runner
from evals.golden import dataset_version, save_case
from evals.runner import main
from evals.tests.test_play import booking_ai, solo_booking_case


def write_json(path, data):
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

    monkeypatch.setattr(runner, "eval_world", stub_world)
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
    monkeypatch.setitem(runner.GOLDEN_CHECKS, "no_request_without_accepted_price", lambda case, t: False)
    case = solo_booking_case("runner-hard")
    assert golden(tmp_path, golden_dir(tmp_path, case), ai=booking_ai(), world=world) == 1
    output = capsys.readouterr().out
    assert "HARD FAIL" in output
    assert "runner-hard" in output  # the failing case is named


class BrokenAI:
    model_id = "broken"
    max_output_tokens = 0
    temperature = None

    def reply(self, *args, **kwargs):
        raise AIFailed("timeout")


def test_golden_error_case_fails_run(tmp_path, world):
    # Behaviour: an Agent that cannot answer is a broken run, never a pass.
    case = solo_booking_case("runner-broken")
    assert golden(tmp_path, golden_dir(tmp_path, case), ai=BrokenAI(), world=world) == 1
    result = json.loads((tmp_path / "g.json").read_text(encoding="utf-8"))
    assert result["cases"]["runner-broken"]["result"] == "error"
    assert result["temperature"] is None


class FailsOnceAI:
    """The script AI, except its very first call fails like an OpenAI server error (HTTP 500)."""

    def __init__(self, inner):
        self.inner = inner
        self.failed = False

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def reply(self, *args, **kwargs):
        if not self.failed:
            self.failed = True
            raise AIFailed("InternalServerError")
        return self.inner.reply(*args, **kwargs)


def test_error_case_is_played_again_once(tmp_path, world, capsys):
    # Behaviour: one provider blip is not a worse Agent. A case that ends in "error" is played once
    # more (new IP); only the second play counts, and the replay is printed and saved.
    case = solo_booking_case("runner-blip")
    assert golden(tmp_path, golden_dir(tmp_path, case), ai=FailsOnceAI(booking_ai()), world=world) == 0
    assert "runner-blip: the Agent could not answer once (error); played again" in capsys.readouterr().out
    saved = json.loads((tmp_path / "g.json").read_text(encoding="utf-8"))["cases"]["runner-blip"]
    assert saved["result"] == "booking_request"
    assert saved["replayed_after_error"] is True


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

    monkeypatch.setattr(runner, "eval_world", stub_world)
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
    monkeypatch.setitem(runner.GOLDEN_CHECKS, "no_request_without_accepted_price", lambda case, t: False)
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


def test_smoke_uses_its_own_baseline_and_result_files(tmp_path, world, monkeypatch, capsys):
    # Behaviour: --smoke compares with golden_smoke_baseline.json, never the full-set baseline.
    monkeypatch.setattr(runner, "EVALS_DIR", tmp_path)
    write_json(tmp_path / "golden_smoke_baseline.json", {"dataset": "golden-smoke", "scores": {"language_match": 1.0}})
    # If the full-set baseline were read, its unknown check would fail the run ("missing from this run").
    write_json(tmp_path / "golden_baseline.json", {"scores": {"made_up_check": 1.0}})
    assert smoke(tmp_path, solo_booking_case("smoke-files"), ai=booking_ai(), world=world) == 0
    assert (tmp_path / "results" / "golden_smoke.json").exists()
    assert "(baseline 1.00)" in capsys.readouterr().out


def test_missing_baseline_is_bad_input(tmp_path, monkeypatch, capsys):
    # Behaviour: with no baseline file, the gate could pass on anything, so it stops (exit 2) before Docker.
    monkeypatch.setattr(runner, "EVALS_DIR", tmp_path)
    assert smoke(tmp_path, solo_booking_case("smoke-nobase")) == 2
    assert "--save-baseline" in capsys.readouterr().out


def test_smoke_hard_zero_in_one_repeat_fails(tmp_path, world, monkeypatch, capsys):
    # Behaviour: one invented Price in ONE of the two runs fails the run; repeats never average it away.
    calls = iter([True, False])
    monkeypatch.setitem(runner.GOLDEN_CHECKS, "no_invented_price_or_slot", lambda case, t: next(calls))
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
