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


def test_runner_passes_on_placeholder(tmp_path):
    # Behaviour: the committed dataset and baseline pass, and the result names both versions (AR-17).
    out = tmp_path / "r.json"
    assert main(["--out", str(out)]) == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["prompt_version"] == "placeholder-v1"
    assert result["dataset_version"] == "1"
    assert result["scores"] == {"reply_not_empty": 1.0, "contains_expected": 1.0, "reply_is_short": 1.0}
    assert result["passed"] is True


def test_runner_prints_score_per_check(tmp_path, capsys):
    # Behaviour: one score line per check, then PASS (FR-5).
    main(["--out", str(tmp_path / "r.json")])
    output = capsys.readouterr().out
    assert "reply_not_empty    1.00" in output
    assert "contains_expected  1.00" in output
    assert output.strip().endswith("PASS")


def test_runner_fails_below_baseline(tmp_path, capsys):
    # Behaviour: a score below the baseline exits 1, so CI can fail on it.
    dataset = write_json(
        tmp_path / "d.json",
        {
            "name": "placeholder",
            "version": "1",
            "cases": [{"id": "x", "message": "Hello", "expected_contains": "booking"}],
        },
    )
    out = tmp_path / "r.json"
    assert main(["--dataset", dataset, "--out", str(out)]) == 1
    output = capsys.readouterr().out
    assert "contains_expected: 0.00 is more than 0.05 below baseline 1.00" in output
    assert "FAIL" in output
    assert json.loads(out.read_text(encoding="utf-8"))["passed"] is False


def test_runner_rejects_empty_dataset(tmp_path, capsys):
    # Behaviour: zero cases is bad input (exit 2), not a fake pass.
    dataset = write_json(tmp_path / "d.json", {"name": "placeholder", "version": "1", "cases": []})
    assert main(["--dataset", dataset, "--out", str(tmp_path / "r.json")]) == 2
    assert "ERROR" in capsys.readouterr().out


GOOD_DATASET = {
    "name": "placeholder",
    "version": "1",
    "cases": [{"id": "greeting-en", "message": "Hello", "expected_contains": "namaste"}],
}
GOOD_BASELINE = {"dataset": "placeholder", "scores": {"reply_not_empty": 1.0, "contains_expected": 1.0}}


@pytest.mark.parametrize(
    "which, content",
    [
        ("baseline", {"scores": {"reply_not_empty": "high"}}),  # score is not a number
        ("baseline", {"scores": ["reply_not_empty"]}),  # scores is not an object
        ("baseline", {"dataset": "placeholder"}),  # scores is missing
        ("dataset", ["not", "an", "object"]),  # dataset is a list
        ("dataset", {"name": "placeholder", "cases": GOOD_DATASET["cases"]}),  # version is missing
        ("dataset", {"name": "placeholder", "version": "1", "cases": "Hello"}),  # cases is not a list
        (
            "dataset",
            {"name": "placeholder", "version": "1", "cases": [{"id": "x", "message": "Hello"}]},
        ),  # case field missing
    ],
)
def test_runner_rejects_malformed_file(tmp_path, capsys, which, content):
    # Behaviour: a file with the wrong shape is bad input (exit 2) and the message names the file, never a crash.
    files = {"dataset": GOOD_DATASET, "baseline": GOOD_BASELINE}
    files[which] = content
    dataset = write_json(tmp_path / "my_dataset.json", files["dataset"])
    baseline = write_json(tmp_path / "my_baseline.json", files["baseline"])
    code = main(["--dataset", dataset, "--baseline", baseline, "--out", str(tmp_path / "r.json")])
    output = capsys.readouterr().out
    assert code == 2
    assert "ERROR" in output
    assert f"my_{which}.json" in output


def test_runner_rejects_broken_json(tmp_path, capsys):
    # Behaviour: a file that is not valid JSON is bad input (exit 2) and names the file.
    dataset = tmp_path / "broken.json"
    dataset.write_text("{not json", encoding="utf-8")
    assert main(["--dataset", str(dataset), "--out", str(tmp_path / "r.json")]) == 2
    assert "broken.json" in capsys.readouterr().out


def test_runner_rejects_non_utf8_file(tmp_path, capsys):
    # Behaviour: a file that is not UTF-8 text is bad input (exit 2), not a crash.
    dataset = tmp_path / "latin.json"
    dataset.write_bytes(b'{"name": "caf\xe9"}')
    assert main(["--dataset", str(dataset), "--out", str(tmp_path / "r.json")]) == 2
    assert "latin.json" in capsys.readouterr().out


def test_runner_missing_dataset_file(tmp_path, capsys):
    # Behaviour: a missing dataset file is bad input (exit 2) and names the file.
    assert main(["--dataset", str(tmp_path / "gone.json"), "--out", str(tmp_path / "r.json")]) == 2
    assert "gone.json" in capsys.readouterr().out


def test_runner_new_check_without_baseline(tmp_path, capsys):
    # Behaviour: a check with no baseline entry prints "(no baseline)" and does not fail the run.
    baseline = write_json(tmp_path / "b.json", {"scores": {"reply_not_empty": 1.0}})
    assert main(["--baseline", baseline, "--out", str(tmp_path / "r.json")]) == 0
    assert "contains_expected  1.00  (no baseline)" in capsys.readouterr().out


def test_runner_overwrites_result_file(tmp_path):
    # Behaviour: a second run replaces the result file; it still holds exactly one JSON object.
    out = tmp_path / "r.json"
    main(["--out", str(out)])
    main(["--out", str(out)])
    assert json.loads(out.read_text(encoding="utf-8"))["passed"] is True


def test_runner_does_not_hide_check_bugs(tmp_path, monkeypatch):
    # Behaviour: a bug inside a check keeps its real error; it is not reported as a bad input file.
    def broken_check(case, reply):
        return case["no_such_field"]

    monkeypatch.setitem(runner.CHECKS, "broken", broken_check)
    with pytest.raises(KeyError):
        main(["--out", str(tmp_path / "r.json")])


def test_runner_missing_baseline_file(tmp_path, capsys):
    # Behaviour: a missing baseline file is bad input (exit 2), and the message names the file.
    missing = tmp_path / "no_such_baseline.json"
    assert main(["--baseline", str(missing), "--out", str(tmp_path / "r.json")]) == 2
    assert "no_such_baseline.json" in capsys.readouterr().out


# ---------------------------------------------------------------- golden mode (Story 7.2)


def golden_dir(tmp_path, *cases):
    folder = tmp_path / "golden"
    for case in cases:
        save_case(case, folder, overwrite=False)
    folder.mkdir(exist_ok=True)
    return folder


def golden(tmp_path, folder, argv_extra=(), **kwargs) -> int:
    argv = ["--golden", "--cases-dir", str(folder), "--out", str(tmp_path / "g.json"), *argv_extra]
    return main(argv, **kwargs)


def test_golden_no_reviewed_cases_exits_2(tmp_path, capsys):
    assert golden(tmp_path, golden_dir(tmp_path)) == 2
    assert "no reviewed cases" in capsys.readouterr().out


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
    write_json(tmp_path / "b.json", {"scores": {"language_match": 1.0, "made_up_check": 1.0}})
    case = solo_booking_case("baseline-replace")
    assert save_baseline(tmp_path, golden_dir(tmp_path, case), ai=booking_ai(), world=world) == 0
    assert "made_up_check" not in json.loads((tmp_path / "b.json").read_text(encoding="utf-8"))["scores"]
