# Story 8.5 The Full App Runs on AWS for an Interview — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (CLAUDE.md: native build in this session; checkpoint after each CORE task). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `infra/terraform/deploy.sh <sha>` puts the full app on AWS behind HTTPS, runs migrations and the demo seed, and proves it works; the E2E tests pass against that URL; the UJ-4 demo works with the real Agent; `destroy.sh` leaves nothing billable.

**Architecture:** Story 1.7 built the AWS stack, but it is HTTP only, so browsers drop our `__Host-` cookies (log-in and Chat Page fail). We put **CloudFront** in front of the ALB: it gives a free `https://<id>.cloudfront.net` address with a real certificate. The ALB accepts traffic only from CloudFront. The stack runs in `APP_ENV=demo` (Demo log-in on) and has two AI modes: `fake` (for the E2E run; the "fake-book" line only works with FakeAI) and `openai` (for the interview). `deploy.sh` runs the demo seed as a one-off ECS task after `terraform apply`.

**Tech Stack:** Terraform 1.17.2, AWS provider `~> 6.0` (CloudFront, ECS run-task), bash + AWS CLI, pytest (fake `terraform`/`aws`/`curl`), `terraform test` with `mock_provider`, Playwright.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 8.5: The full app runs on AWS for an interview" (FR-6, FR-29, SM-1). Base: `docs/superpowers/plans/2026-11-12-story-1-7-aws-staging.md` (its Global Constraints still hold unless changed below).

## User decisions (2026-12-18)

- HTTPS: **CloudFront** default certificate (no domain, no DNS work). Needs one admin re-apply of `bootstrap/`.
- Real AI on AWS: **OpenAI `gpt-6-luna`**, like the demo and the evals. This replaces "Claude" in the story text (decision of 2026-12-04).
- Two AI modes: `fake` for the E2E run, `openai` for the interview demo.
- Plan review (Opus, 2026-12-18) gaps folded in below. Cut: the workflow `ai` input (no AC needs it; the interview runs from the laptop, and the OpenAI key stays out of the GitHub environment). GitHub deploys always use `fake`.

## Global Constraints

- Every Story 1.7 constraint still holds (region `ap-south-1`, `sevadesk-staging` names, tags, no NAT, no EIP, destroy really deletes, no account IDs in git).
- CloudFront distribution: `comment = "sevadesk-staging"` (check-clean finds it by this), `price_class = "PriceClass_200"` (includes India), `viewer_certificate { cloudfront_default_certificate = true }`, `viewer_protocol_policy = "redirect-to-https"`, all 7 methods allowed, origin = ALB DNS name with `origin_protocol_policy = "http-only"`.
- CloudFront cache policy: AWS managed `Managed-CachingDisabled`. Origin request policy: AWS managed `Managed-AllViewer` (forwards the viewer's **Host**, cookies, query strings, headers). The Host must reach the backend unchanged, or `core/origin_guard.py` refuses every write.
- ALB ingress port 80: only from the managed prefix list `com.amazonaws.global.cloudfront.origin-facing`. No `0.0.0.0/0` on the ALB.
- Public URL output: `https://${aws_cloudfront_distribution.main.domain_name}`.
- `APP_ENV = "demo"` on backend and worker (Demo log-in and the demo Chat Page notice need it).
- `TRUSTED_PROXY_HOPS = "2"` on backend and worker (CloudFront + ALB). Default in code: `1` (Caddy alone).
- Variable `ai_provider`: `"fake"` or `"openai"`, default `"fake"` (no key, no cost). `"openai"` → `AI_MODEL = "gpt-6-luna"` and the key from Secrets Manager secret `sevadesk-staging/openai-api-key` (`recovery_window_in_days = 0`). `"fake"` → `AI_MODEL = "fake"`, no secret resource.
- Variable `openai_api_key`: `sensitive = true`, default `""`, must be non-empty when `ai_provider = "openai"`. Comes from `TF_VAR_openai_api_key`, never in git. It lives in the S3 state (private, encrypted), like the DB password.
- Langfuse stays off on AWS (no keys). Traces stay off (no collector).
- Deployer may use `cloudfront:*` (global service, no region condition). Accepted risk, written in code and runbook: it could change other projects' CloudFront distributions in this shared account.
- Demo seed command: `python -m app.modules.demo reset` in container `backend`, run with `aws ecs run-task` on the backend task definition. Exit code must be `0`.

## Review Focus

1. **Writes refused behind CloudFront** — if CloudFront sends the ALB's host instead of the viewer's, every POST gets 403 `origin_refused`. Test in Task 3 (`cloudfront_forwards_viewer_host`), and Task 6 live E2E.
2. **Everyone shares one rate limit** — behind two proxies the last `X-Forwarded-For` value is the CloudFront edge, not the visitor. Test in Task 1 (`test_two_hops_uses_the_value_cloudfront_added`).
3. **ALB reachable without HTTPS** — a direct `http://<alb>` call skips TLS and can fake `X-Forwarded-For`. Test in Task 3 (`alb_only_from_cloudfront`).
4. **Destroy fails or leaves CloudFront** — `destroy.sh` must not need the OpenAI key; check-clean must see a leftover distribution. Tests in Task 4 (`fake_needs_no_key`) and Task 5 (`test_check_clean_reports_cloudfront`).
5. **Seed fails silently** — the one-off task can stop with a non-zero code while `run-task` itself succeeds. Test in Task 5 (`test_failed_seed_fails_the_deploy`).

---

### Task 1: Client IP behind two proxies (CORE)

**Files:**
- Modify: `backend/app/core/settings.py` (add `trusted_proxy_hops`)
- Modify: `backend/app/core/client_ip.py`
- Test: `backend/tests/unit/test_client_ip.py` (exists; reuse its `request()` helper). Add an autouse fixture that sets `DATABASE_URL` and `REDIS_URL` with `monkeypatch.setenv` and calls `get_settings.cache_clear()` before and after each test (copy `tests/unit/test_agent_ai.py:41-52`). Without it, `client_ip()` now calls `get_settings()` and every test raises a ValidationError in CI.

**Interfaces:**
- Produces: `Settings.trusted_proxy_hops: PositiveInt = 1` (env `TRUSTED_PROXY_HOPS`). `client_ip(request)` signature unchanged.

- [ ] **Step 1: Write the failing tests** (set `TRUSTED_PROXY_HOPS` with `monkeypatch.setenv`, then `get_settings.cache_clear()`)
  - `test_one_hop_uses_the_last_value`: hops 1, `"9.9.9.9, 1.2.3.4"` → `"1.2.3.4"`.
  - `test_two_hops_uses_the_value_cloudfront_added`: hops 2, `"9.9.9.9, 1.2.3.4, 5.6.7.8"` → `"1.2.3.4"` (9.9.9.9 = faked by the visitor, 5.6.7.8 = CloudFront edge added by the ALB).
  - `test_two_hops_with_one_value_uses_it`: hops 2, `"1.2.3.4"` → `"1.2.3.4"`.
- [ ] **Step 2: Run** `wsl --cd ... uv run pytest tests/unit/test_client_ip.py -v` → the two-hop tests FAIL.
- [ ] **Step 3: Implement.** Pick `values[max(0, len(values) - hops)]`; the IPv6 and "not an IP" rules stay. Update the file's header comment: one proxy locally (Caddy), two on AWS (CloudFront appends the visitor, the ALB appends CloudFront).
- [ ] **Step 4: Run** the file plus `tests/unit -k "ip"` → PASS.
- [ ] **Step 5: Commit** `feat(core): client IP trusts a set number of proxy hops (#44)`.
- [ ] **CHECKPOINT** (CORE).

### Task 2: Deployer may manage CloudFront (CORE)

**Files:**
- Modify: `infra/terraform/bootstrap/iam.tf` (new statement `Sid = "CloudFrontIsGlobal"`, `Action = ["cloudfront:*"]`, `Resource = "*"`, no region condition; accepted-risk comment)
- Test: `infra/terraform/bootstrap/tests/bootstrap.tftest.hcl`

- [ ] **Step 1: Failing test** `run "deployer_can_manage_cloudfront"`: `anytrue([for s in jsondecode(aws_iam_policy.deployer.policy).Statement : contains(flatten([s.Action]), "cloudfront:*") && !can(s.Condition)])`.
- [ ] **Step 2: Run** `terraform -chdir=infra/terraform/bootstrap test` → FAIL.
- [ ] **Step 3: Add the statement.**
- [ ] **Step 4: Run** bootstrap test + `terraform fmt -check -recursive infra/terraform` → PASS.
- [ ] **Step 5: Commit** `feat(infra): deployer role may manage CloudFront (#44)`.
- [ ] **CHECKPOINT** (CORE). Remind: the user must re-apply bootstrap with the admin profile before the first live deploy (Task 6).

### Task 3: HTTPS front door — CloudFront, ALB locked to it (CORE)

**Files:**
- Create: `infra/terraform/staging/cdn.tf` (distribution + data sources for the two managed policies)
- Modify: `infra/terraform/staging/network.tf` (ALB ingress from the prefix list; data source `aws_ec2_managed_prefix_list.cloudfront`)
- Modify: `infra/terraform/staging/outputs.tf` (`url` = CloudFront https)
- Test: `infra/terraform/staging/tests/app.tftest.hcl`, `network_data.tftest.hcl` (add `override_data` for the prefix list id and the two policy ids)

- [ ] **Step 1: Failing tests**
  - `run "url_is_https_cloudfront"`: `startswith(output.url, "https://")` and the distribution's `one(viewer_certificate).cloudfront_default_certificate`.
  - `run "cloudfront_forwards_viewer_host"`: default cache behavior `origin_request_policy_id == data.aws_cloudfront_origin_request_policy.all_viewer.id`, `cache_policy_id == data.aws_cloudfront_cache_policy.disabled.id`, `viewer_protocol_policy == "redirect-to-https"`, `length(allowed_methods) == 7`.
  - `run "alb_only_from_cloudfront"`: the ALB ingress rule has `prefix_list_id == data.aws_ec2_managed_prefix_list.cloudfront.id` and `cidr_ipv4 == null`.
  - `run "cloudfront_found_by_check_clean"`: `comment == "sevadesk-staging"`.
- [ ] **Step 2: Run** `terraform -chdir=infra/terraform/staging test` → FAIL.
- [ ] **Step 3: Implement** per Global Constraints. Comments explain: why CloudFront (free cert, no domain), why AllViewer (Host → origin guard), why no caching (every page is per-user).
- [ ] **Step 4: Run** staging tests + `validate` + `fmt -check` → PASS.
- [ ] **Step 5: Commit** `feat(infra): HTTPS on AWS staging through CloudFront (#44)`.
- [ ] **CHECKPOINT** (CORE).

### Task 4: Demo mode and the two AI modes (CORE)

**Files:**
- Modify: `infra/terraform/staging/variables.tf` (`ai_provider` with validation `contains(["fake","openai"], ...)`; `openai_api_key` sensitive with validation `var.ai_provider != "openai" || length(var.openai_api_key) > 0`)
- Modify: `infra/terraform/destroy.sh` (pass `-var ai_provider=fake -var openai_api_key=`: a `-var` beats an exported `TF_VAR_*`, so a leftover `TF_VAR_ai_provider=openai` in the shell can never block destroy)
- Modify: `infra/terraform/staging/data.tf` (secret `aws_secretsmanager_secret.openai_api_key` + version, `count = var.ai_provider == "openai" ? 1 : 0`)
- Modify: `infra/terraform/staging/app.tf` (env: `APP_ENV=demo`, `TRUSTED_PROXY_HOPS=2`, `AI_PROVIDER`, `AI_MODEL`; worker secrets add `OPENAI_API_KEY` in openai mode only; `task_exec_secret` policy lists both secret ARNs)
- Modify: `infra/terraform/staging/outputs.tf` (seed outputs: `cluster`, `backend_task_definition` (family), `seed_network` = CLI shorthand `awsvpcConfiguration={subnets=[a,b,c],securityGroups=[sg],assignPublicIp=ENABLED}`)
- Test: `app.tftest.hcl`

- [ ] **Step 1: Failing tests**
  - `run "demo_mode_on"`: backend and worker env have `APP_ENV=demo` and `TRUSTED_PROXY_HOPS=2`.
  - `run "fake_needs_no_key"` (default vars): worker env `AI_PROVIDER=fake`, `AI_MODEL=fake`; `length(aws_secretsmanager_secret.openai_api_key) == 0`.
  - `run "openai_key_from_secret"` (`ai_provider="openai"`, `openai_api_key="sk-test"`): worker `AI_MODEL=gpt-6-luna`; `OPENAI_API_KEY` is in `secrets`, not in `environment`; backend has no `OPENAI_API_KEY`.
  - Script test in `backend/tests/unit/test_aws_scripts.py`: `test_destroy_ignores_exported_ai_provider` — with `TF_VAR_ai_provider=openai` set and no key, the destroy call is exactly `terraform -chdir=staging destroy -auto-approve -input=false -var image_tag=destroy -var ai_provider=fake -var openai_api_key=`.
  - `run "openai_without_key_refused"`: `ai_provider="openai"`, no key → `expect_failures = [var.openai_api_key]`.
- [ ] **Step 2: Run** staging tests → FAIL.
- [ ] **Step 3: Implement.** Only the worker gets the key (the API never calls the AI).
- [ ] **Step 4: Run** staging tests + `validate` + `fmt -check` → PASS.
- [ ] **Step 5: Commit** `feat(infra): AWS runs in demo mode with a fake or OpenAI Agent (#44)`.
- [ ] **CHECKPOINT** (CORE).

### Task 5: deploy.sh seeds and checks the demo; check-clean sees CloudFront (CORE)

**Files:**
- Modify: `infra/terraform/deploy.sh`, `infra/terraform/check-clean.sh`
- Test: `backend/tests/unit/test_aws_scripts.py` (fake terraform answers `output -raw <name>` from `FAKE_TF_<NAME>`, with `url` → `FAKE_URL`; fake aws gets `cloudfront *` → `FAKE_AWS_CLOUDFRONT`, `ecs run-task` → `FAKE_TASK_ARN`, `ecs describe-tasks` → `FAKE_SEED_EXIT` default `0`; fake curl answers `/api/v1/demo` with `FAKE_DEMO` default `{"enabled":true,"chat_slug":"abc"}`)

**deploy.sh rules:** `export MSYS_NO_PATHCONV=1` and strip `\r` from every captured `aws` answer (Windows AWS CLI, same as `check-clean.sh:22-23`). If the task ARN is empty or `None`, print the `run-task` failures and exit 1. If the exit code is not `0` (including `None` after a failed image pull), print `tasks[0].stoppedReason` and exit 1.

**deploy.sh order:** init → apply → seed (`aws ecs run-task --cluster C --task-definition T --launch-type FARGATE --network-configuration N --overrides '{"containerOverrides":[{"name":"backend","command":["python","-m","app.modules.demo","reset"]}]}' --query 'tasks[0].taskArn' --output text` → `aws ecs wait tasks-stopped --cluster C --tasks ARN` → `aws ecs describe-tasks --cluster C --tasks ARN --query 'tasks[0].containers[0].exitCode' --output text` must be `0`) → hello version check (unchanged) → `curl -fsS $url/api/v1/demo` must contain `"enabled":true` and a non-null `chat_slug` → "staging is live".

- [ ] **Step 1: Failing tests** (update `test_deploy_order` to the new full call list)
  - `test_deploy_order` — the exact order above.
  - `test_failed_seed_fails_the_deploy`: `FAKE_SEED_EXIT=1` → exit 1, stderr names the seed, no "staging is live".
  - `test_seed_not_started_fails_the_deploy`: `FAKE_TASK_ARN=None` → exit 1, no `ecs wait` call.
  - `test_seed_handles_windows_line_ends`: the fake aws prints `arn\r` and `0\r` (`FAKE_AWS_CRLF=1`) → exit 0, and the wait call holds the ARN without `\r`.
  - `test_deploy_fails_when_demo_is_off`: `FAKE_DEMO='{"enabled":false,"chat_slug":null}'` → exit 1.
  - `test_check_clean_reports_cloudfront`: `FAKE_AWS_CLOUDFRONT=E123` → `LEFTOVER: cloudfront E123`, exit 1.
  - `test_destroy_then_checks_clean` stays green (destroy needs no key: default `fake`).
- [ ] **Step 2: Run** `wsl --cd ... uv run pytest tests/unit/test_aws_scripts.py -v` → FAIL.
- [ ] **Step 3: Implement.** check-clean: `ask cloudfront list-distributions --query "DistributionList.Items[?Comment=='sevadesk-staging'].Id"`.
- [ ] **Step 4: Run** the file → PASS.
- [ ] **Step 5: Commit** `feat(infra): deploy seeds the demo and checks it; clean check covers CloudFront (#44)`.
- [ ] **CHECKPOINT** (CORE).

### Task 6: E2E address, runbook (STANDARD/BOILERPLATE)

**Files:**
- Modify: `frontend/e2e/support/api.ts` (`BASE_URL = (process.env.E2E_BASE_URL ?? "https://localhost").replace(/\/+$/, "")` — a trailing `/` would break the `Origin` header match and every write would get 403)
- Modify: `frontend/e2e/journeys/uj3-owner-setup.e2e.ts:61` (build the chat-link pattern from `BASE_URL`, regex-escaped, not `localhost`)
- Modify: `infra/terraform/README.md` (Part 7: OpenAI project budget instead of Anthropic; the $3 app budget counter lives in Valkey and starts at 0 on every deploy, so the OpenAI dashboard budget is the only lasting cap; accepted risk: the prefix list lets ANY CloudFront distribution reach the ALB and set its own Host/Origin/X-Forwarded-For, browser cookies stay bound to our domain, a secret origin header is not worth it for a short-lived stack; GitHub workflow deploys `fake` only; Part 1b: re-apply bootstrap for CloudFront; Part 3: HTTPS URL, `TF_VAR_ai_provider`; new "Interview run" part: deploy fake → E2E → deploy openai → UJ-4 → destroy; remove the "log-in needs TLS" note; cost row for CloudFront ≈ $0; deploy now ~20 min because CloudFront takes 5–15 min, destroy too)
- [ ] **Step 1: Implement** (no new unit test: the E2E run itself in Task 7 proves it).
- [ ] **Step 2: Run** `npx tsc --noEmit` and `npx eslint e2e` in frontend (PowerShell) → clean. Local E2E stack still passes UJ-3 on one project (`npx playwright test uj3 --project chromium-desktop`).
- [ ] **Step 3: Commit** `feat: E2E can target any URL; AWS runbook for the interview (#44)`.

### Task 7: Live run on AWS (needs the user; costs money)

Ask the user before each paid step. Evidence goes in the PR body.

- [ ] User re-applies bootstrap with the admin profile (README Part 1b). Check the plan shows only the policy change. Then `aws cloudfront list-distributions --profile sevadesk-staging` must not say AccessDenied or "account must be verified".
- [ ] **Branch images** (CI pushes images only on `main`, `ci.yml:264,274`; AC 1 needs the current version): the user logs in to GHCR with a token that has `write:packages`, then `docker buildx build --platform linux/arm64 --build-arg APP_VERSION=$SHA -t ghcr.io/nithinmanayilghub/sevadesk-backend:$SHA --push backend` and the same for `frontend` (SHA = pushed branch HEAD). Check with `docker manifest inspect`.
- [ ] `infra/terraform/deploy.sh $SHA` (default `fake`) → `staging is live: https://...` (AC 1).
- [ ] E2E: `$env:E2E_BASE_URL='https://<id>.cloudfront.net'; npx playwright test` → all pass (AC 2).
- [ ] `TF_VAR_ai_provider=openai TF_VAR_openai_api_key=... deploy.sh <sha>` → worker replaced.
- [ ] UJ-4 by hand: book on the demo Chat Page (tab 1), confirm via "Demo log-in" (tab 2), tab 1 shows "Confirmed" within 5 s (AC 3).
- [ ] `destroy.sh` → `clean: no billable staging resources` (AC 4).
- [ ] Sprint status `8-5-...: done`; PR closes #44.
