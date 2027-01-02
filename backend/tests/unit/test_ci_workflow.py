# Text checks on .github/workflows/ci.yml: job order and the safety rules for fork PRs.
import re
import subprocess
from pathlib import Path

import pytest

# backend/tests/unit/<this file> -> parents[3] is the repo root.
WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "ci.yml"
PUSH_CONDITION = "github.event_name == 'push' && github.ref == 'refs/heads/main'"
# Story 8.5: images are also pushed by a run started by hand ("Run workflow", any branch), so a
# branch can be tried on AWS before merge. Only people with write access can start one.
PUBLISH_CONDITION = f"({PUSH_CONDITION}) || github.event_name == 'workflow_dispatch'"


def _text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def _job_block(job: str) -> str:
    """Return the text of one job: from '  <job>:' to the next job (or end of file)."""
    jobs_part = _text().split("\njobs:\n", 1)[1]
    match = re.search(rf"^  {job}:\n(.*?)(?=^  \w[\w-]*:\n|\Z)", jobs_part, re.S | re.M)
    assert match, f"job '{job}' not found in ci.yml"
    return match.group(1)


# Behaviour: fork PRs must never run with secrets, so the risky trigger is banned.
def test_ci_workflow_never_uses_pull_request_target():
    assert "pull_request_target" not in _text()


# Behaviour (Story 8.4): the jobs run one after another, never side by side:
# lint -> test -> e2e -> eval -> build -> deploy. A red job stops every job after it, and deploy
# (main only) comes last, so nothing red ever deploys.
def test_ci_jobs_run_in_order():
    assert "needs:" not in _job_block("lint")
    assert re.search(r"^    needs: lint$", _job_block("test"), re.M)
    assert re.search(r"^    needs: test$", _job_block("e2e"), re.M)
    assert re.search(r"^    needs: e2e$", _job_block("eval"), re.M)
    assert re.search(r"^    needs: eval$", _job_block("build"), re.M)
    assert re.search(r"^    needs: build$", _job_block("deploy"), re.M)


# Behaviour (Story 8.4): the E2E journeys run on the FakeAI stack, and a failure keeps the report
# with its traces (the AC: "the test report has a trace of the failed steps").
def test_ci_e2e_runs_the_journeys_and_keeps_the_report_on_failure():
    e2e = _job_block("e2e")
    assert "-f docker-compose.e2e.yml" in e2e
    assert "run: npm run e2e" in e2e
    upload = e2e[e2e.index("Upload the report and traces") :]
    assert "if: failure()" in upload
    assert "frontend/playwright-report" in upload


# Behaviour: only the build job can write packages, and it pushes only on main.
def test_ci_only_build_on_main_can_write_packages():
    text = _text()
    top_level = text.split("\njobs:\n", 1)[0]
    assert re.search(r"^permissions:\n  contents: read$", top_level, re.M)
    assert "packages: write" not in top_level
    for job in ("lint", "test", "eval", "deploy"):
        assert "packages: write" not in _job_block(job)
    build = _job_block("build")
    assert "packages: write" in build
    assert build.count(f"push: ${{{{ {PUBLISH_CONDITION} }}}}") == 2
    assert f"if: {PUBLISH_CONDITION}" in build  # the ghcr.io login step


# Behaviour: every setup-uv step pins Python 3.14 with a real input (not an ignored one).
def test_ci_pins_python_version():
    text = _text()
    assert "python-version-file" not in text
    assert text.count('python-version: "3.14"') == text.count("astral-sh/setup-uv@") == 3


# Behaviour: only a push to main, after a green build, can deploy. PRs never reach the secrets.
def test_deploy_runs_only_on_main_after_build():
    deploy = _job_block("deploy")
    assert f"if: {PUSH_CONDITION}" in deploy
    assert "name: demo" in deploy
    # SSH must check the server's identity (known_hosts); never skip that check.
    assert "StrictHostKeyChecking=no" not in _text()


# Behaviour: the job deploys this exact commit, then checks the public URL reports it.
def test_deploy_checks_the_public_url_for_this_commit():
    deploy = _job_block("deploy")
    assert "/opt/sevadesk/deploy.sh ${{ github.sha }}" in deploy
    assert "/api/v1/hello" in deploy
    assert ".version == $v" in deploy


# Behaviour: every PR checks the Terraform files (format, validate, and the mock tests of both stacks).
def test_lint_runs_terraform_tests():
    lint = _job_block("lint")
    assert "hashicorp/setup-terraform@" in lint
    assert "terraform fmt -check -recursive infra/terraform" in lint
    for stack in ("bootstrap", "staging"):
        assert f"-chdir=infra/terraform/{stack} init -backend=false" in lint
        assert f"-chdir=infra/terraform/{stack} validate" in lint
        assert f"-chdir=infra/terraform/{stack} test" in lint


# Behaviour: the backend image reports its commit as its version; the worker reuses that image.
def test_images_carry_the_commit_version():
    assert "APP_VERSION=${{ github.sha }}" in _job_block("build")
    assert "sevadesk-worker" not in _text()


# Behaviour: CI runs the tenant-isolation suite (FR-11) once, as its own named step. The next step runs
# every OTHER backend test, so no test is lost and none runs twice. The first step only records its
# coverage; the second step adds to it and checks the 80 percent minimum for both.
def test_ci_runs_the_isolation_suite_once():
    test = _job_block("test")
    isolation = "        run: uv run pytest -m isolation --cov --cov-report= --cov-fail-under=0\n"
    the_rest = '        run: uv run pytest -m "not isolation" --cov --cov-append\n'
    assert test.count("run: uv run pytest") == 2
    assert test.index("Tenant isolation suite (FR-11)") < test.index(isolation)
    assert test.index(isolation) < test.index("Backend tests (coverage gate)") < test.index(the_rest)


# Regression (2026-12-30, the run on PR #149): a slow Ubuntu server gave the browsers' Linux libraries
# at a crawl for 29 minutes, until the whole job was cancelled. Now each install has its own limit and
# one retry, and the limits together stay under the job's 30 minutes.
def test_e2e_browser_install_has_a_time_limit_and_one_retry():
    e2e = _job_block("e2e")
    libraries = re.findall(
        r'sudo env "PATH=\$PATH" timeout --kill-after=10 (\d+)m npx playwright install-deps chromium webkit firefox',
        e2e,
    )
    browsers = re.findall(r"timeout --kill-after=10 (\d+)m npx playwright install chromium webkit firefox", e2e)
    assert libraries == ["5", "10"]
    assert browsers == ["3", "3"]
    assert e2e.count("npx playwright install") == 4  # no install without a limit


# Behaviour: CI builds the frontend, then fails if the Chat Page first load is over 200 KB (NFR-6).
def test_ci_runs_the_chat_page_size_check():
    test = _job_block("test")
    build = re.search(r"- name: Build frontend\n\s+working-directory: frontend\n\s+run: npm run build\n", test)
    size = re.search(
        r"- name: Chat Page size check \(NFR-6, ≤ 200 KB\)\n\s+working-directory: frontend\n"
        r"\s+run: npm run check:chat-size\n",
        test,
    )
    assert build and size
    assert build.start() < size.start()


# Behaviour (Story 7.4): the eval result (scores + each case's chat) is kept even when the gate
# fails, so a failed case can be read; only where the smoke set ran (the same same-repo PR rule).
def test_ci_keeps_the_eval_result_even_on_failure():
    eval_job = _job_block("eval")
    upload = eval_job[eval_job.index("Upload the eval result") :]
    assert "actions/upload-artifact@" in upload
    assert "if: always() && github.event_name == 'pull_request'" in upload
    assert "head.repo.full_name == github.repository" in upload
    assert "evals/results/golden_smoke.json" in upload
    assert "evals/results/assistant.json" in upload


# Behaviour (Story 8.5): CI can be started by hand on a branch. That run checks lint, test and e2e
# (the eval smoke set runs only on PRs), then pushes the branch's images. It never deploys the demo.
def test_ci_can_build_a_branch_by_hand():
    on_part = _text().split("\non:\n", 1)[1].split("\n\n", 1)[0]
    assert re.search(r"^  workflow_dispatch:", on_part, re.M)
    assert f"if: {PUSH_CONDITION}\n" in _job_block("deploy")
    assert "workflow_dispatch" not in _job_block("deploy")


# Regression (2026-12-30, the run on main after PR #141): some GitHub machines have their own program
# on 127.0.0.2:443. Then "443:443" (all addresses) fails with "address already in use", and no
# journey runs. One exact address, 127.0.0.1, does not clash with it.
def test_e2e_stack_listens_on_one_address_only():
    override = WORKFLOW.parents[2] / "infra" / "compose" / "docker-compose.e2e.yml"
    ports = re.findall(r'^\s+- "([\d.:]+)"$', override.read_text(encoding="utf-8"), re.M)
    assert ports == ["127.0.0.1:443:443"]


# --- A pull request with only planning documents skips the slow jobs ---
DOCS_ONLY_SCRIPT = WORKFLOW.parents[1] / "scripts" / "docs-only.sh"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo, check=True, capture_output=True
    )


def _write(repo: Path, name: str) -> None:
    file = repo / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"text of {name}\n", encoding="utf-8")


def _run_docs_only(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(DOCS_ONLY_SCRIPT)], cwd=repo, capture_output=True, text=True)


# Behaviour: the script says "true" only when EVERY changed file is in docs/ or _bmad-output/.
# HEAD is what GitHub checks out for a pull request: the merge of main (first parent) and the branch.
@pytest.mark.parametrize(
    ("changed", "answer"),
    [
        (["docs/learning/gaps.md", "_bmad-output/planning-artifacts/epics.md"], "true"),
        (["docs/notes.md", "backend/app/main.py"], "false"),
        (["README.md"], "false"),
        (["backend/app/modules/agent/prompts/reply.v11.md"], "false"),  # a prompt is code, not a document
        (["frontend/docs/page.tsx"], "false"),  # only the docs folder at the top counts
        ([], "false"),  # nothing changed: run everything
    ],
)
def test_docs_only_script_looks_at_every_changed_file(tmp_path: Path, changed: list[str], answer: str):
    _git(tmp_path, "init", "-b", "main")
    _write(tmp_path, "backend/old.py")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "start")
    _git(tmp_path, "switch", "-c", "branch")
    for name in changed:
        _write(tmp_path, name)
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "--allow-empty", "-m", "change")
    _git(tmp_path, "switch", "main")
    _git(tmp_path, "merge", "--no-ff", "-m", "merge", "branch")

    result = _run_docs_only(tmp_path)

    assert result.returncode == 0, result.stderr
    assert result.stdout == f"docs_only={answer}\n"


# Behaviour: code that MOVES into docs/ is a code change (the old place loses a file).
def test_docs_only_script_sees_code_moved_into_docs(tmp_path: Path):
    _git(tmp_path, "init", "-b", "main")
    _write(tmp_path, "backend/old.py")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "start")
    (tmp_path / "docs").mkdir()
    _git(tmp_path, "mv", "backend/old.py", "docs/old.py")
    _git(tmp_path, "commit", "-m", "move")

    assert _run_docs_only(tmp_path).stdout == "docs_only=false\n"


# Behaviour: when git cannot compare (no parent commit), the script fails. So lint fails and the PR
# stays blocked: it never guesses "documents only".
def test_docs_only_script_fails_when_it_cannot_compare(tmp_path: Path):
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "commit", "--allow-empty", "-m", "start")

    result = _run_docs_only(tmp_path)

    assert result.returncode != 0
    assert "docs_only" not in result.stdout


# Behaviour: lint always runs, and it decides. Only "test" reads the answer; e2e, eval, and build
# need the job before them, so they skip too. GitHub counts a skipped required job as passed, so the
# answer must come from a job that blocks the PR when it fails.
def test_ci_skips_the_slow_jobs_only_for_docs_only_prs():
    lint = _job_block("lint")
    assert not re.search(r"^    if:", lint, re.M)
    assert "docs_only: ${{ steps.changes.outputs.docs_only }}" in lint
    assert "fetch-depth: 2" in lint  # the script needs the first parent of the merge commit
    step = lint[lint.index("id: changes") :].split("- uses:", 1)[0]
    assert "if: github.event_name == 'pull_request'" in step  # main and hand-started runs: never skip
    assert 'run: bash .github/scripts/docs-only.sh >> "$GITHUB_OUTPUT"' in step
    assert re.search(r"^    if: needs\.lint\.outputs\.docs_only != 'true'$", _job_block("test"), re.M)
    for job in ("e2e", "eval", "build"):
        assert not re.search(r"^    if:", _job_block(job), re.M)


# Behaviour (Story 10.1): every pull request also asks the Owner Assistant its 17 questions. A fork
# PR gets no key, so this step has the same "if" as the smoke set.
def test_ci_runs_the_assistant_eval_on_every_pull_request():
    eval_job = _job_block("eval")
    step = eval_job[eval_job.index("name: Run the Owner Assistant questions") :].split("- name:", 1)[0]
    assert "run: uv run --project backend python -m evals.run_assistant_eval" in step
    assert "if: github.event_name == 'pull_request'" in step
    assert "head.repo.full_name == github.repository" in step
    assert "AI_MODEL: gpt-6-luna" in step
