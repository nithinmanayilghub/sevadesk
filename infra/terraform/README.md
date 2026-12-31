# AWS staging — runbook

AWS staging is the full app on AWS: CloudFront (HTTPS) in front of one load balancer, ECS Fargate
(frontend, backend, worker), RDS Postgres, ElastiCache Valkey, Secrets Manager, CloudWatch logs.
Region **ap-south-1 (Mumbai)**. It runs the same GHCR images as the demo, in demo mode
(`APP_ENV=demo`: "Demo log-in" works, demo Businesses are seeded on every deploy).
It is the interview environment (Story 8.5): see **Part 4b — Interview run**.

**It costs money every hour it exists. Deploy, show it, destroy it. Never leave it running.**

Two Terraform stacks:

| Folder | Made | Holds |
|---|---|---|
| `bootstrap/` | once, by hand, with an **admin** login; never destroyed | state bucket, $5 budget, deployer role + boundary |
| `staging/` | per session by `deploy.sh`; removed by `destroy.sh` | everything the app runs on |

All commands below run in **Git Bash** from the repo root, unless a step says otherwise.

---

## Part 0 — Before the first time: check the money

1. AWS console → **Billing and Cost Management → Credits**. Note any credits and their expiry date.
2. **Free plan** accounts end after 6 months or when credits run out. Check your plan on the Billing home page.
3. The $5 budget (Part 1) counts the **real** cost (credits ignored). It covers the **whole account**,
   and this account is shared with other projects, so their spend counts too.

## Part 1 — Bootstrap (once)

You need an **admin** login for this one step. The everyday IAM user cannot create IAM roles.
Use an SSO admin profile (`aws configure sso`) or an admin IAM user's keys
(`aws configure --profile sevadesk-admin`). Do not use the root user.

```bash
cd infra/terraform/bootstrap
export AWS_PROFILE=sevadesk-admin                       # your admin profile name
export TF_VAR_budget_email='you@example.com'            # gets the budget alert; not stored in git
export TF_VAR_laptop_principal_arn="$(aws sts get-caller-identity --profile default --query Arn --output text)"
terraform init
terraform apply                                         # read the plan, then type yes
terraform output                                        # 3 values: copy them for Part 2 and Part 3
unset AWS_PROFILE
cd ../../..
```

- The bootstrap state file `infra/terraform/bootstrap/terraform.tfstate` stays on this laptop (gitignored).
  Keep a copy somewhere safe. If it is lost, the resources still work; they can be imported again.
- Check: `aws budgets describe-budgets --account-id "$(aws sts get-caller-identity --query Account --output text)" --query "Budgets[].BudgetLimit"`
  → `5.0 USD`. A direct email subscriber needs no confirmation.

### Laptop profile for the deployer role

Add this to `~/.aws/config` (`role_arn` = the `deployer_role_arn` output):

```ini
[profile sevadesk-staging]
role_arn = <deployer_role_arn>
source_profile = default
region = ap-south-1
```

Check: `aws sts get-caller-identity --profile sevadesk-staging` → an ARN with `assumed-role/sevadesk-deployer`.
If it says AccessDenied, the everyday IAM user may be missing `sts:AssumeRole`: ask the account admin to allow
`sts:AssumeRole` on the deployer role ARN for that user.

### Part 1b — Re-apply after a bootstrap change (Story 8.5: CloudFront)

Story 8.5 lets the deployer manage CloudFront (`bootstrap/iam.tf`, statement `CloudFrontIsGlobal`).
The deployer cannot change its own rights, so an admin applies this once, with the same commands
as Part 1 (same folder, same `export` lines). The plan must show only `aws_iam_policy.deployer`
changing. Then check CloudFront works for the deployer:

```bash
aws cloudfront list-distributions --profile sevadesk-staging --query "length(DistributionList.Items || `[]`)"
```

It must print a number (other projects' distributions count too). AccessDenied = the re-apply did not happen. "Your account must be verified"
= a new or shared account that AWS has not cleared for CloudFront yet: open a case with AWS Support.

### Check the engine versions (once)

`staging/data.tf` uses Postgres `18` and Valkey `9.0`. Check that Mumbai offers them:

```bash
aws rds describe-db-engine-versions --profile sevadesk-staging --engine postgres --engine-version 18 \
  --query "DBEngineVersions[].EngineVersion" --output text
aws elasticache describe-cache-engine-versions --profile sevadesk-staging --engine valkey \
  --query "CacheEngineVersions[].EngineVersion" --output text
```

If `18` is missing, use the newest Postgres listed. If Valkey `9.0` is missing, use the newest listed.

## Part 2 — GitHub setup (once, BEFORE the PR with aws-staging.yml merges)

If the workflow runs before the environment exists, GitHub creates the environment with **no** approval rule.

1. Repo → **Settings → Environments → New environment** → `aws-staging`.
2. **Required reviewers**: add yourself. (Leave "Prevent self-review" off, so you can approve your own run.)
3. **Deployment branches and tags** → *Selected branches* → add `main`.
4. In that environment, add **secrets** `AWS_ROLE_ARN` (= `deployer_role_arn`) and `BOUNDARY_ARN` (= `boundary_arn`).
5. Add an environment **variable** `TF_STATE_BUCKET` (= `state_bucket`).
   (Secrets are hidden in logs; variables are not. The bucket name is not secret, but it holds the account ID,
   and the workflow hides the account ID with `mask-aws-account-id`.)

## Part 3 — Deploy from the laptop

Pick a commit on `main` that CI has built (its images exist in GHCR):

```bash
export AWS_PROFILE=sevadesk-staging
export TF_STATE_BUCKET='<state_bucket>'
export TF_VAR_boundary_arn='<boundary_arn>'
git fetch origin
infra/terraform/deploy.sh "$(git rev-parse origin/main)"
```

- **First deploy only:** if it fails with a message about a missing service-linked role
  (`AWSServiceRoleForECS`), AWS is still creating it. Run the same command again.
- **First deploy only:** ElastiCache can fail with `408 ... This action cannot be completed now` while AWS
  creates its helper role (`AWSServiceRoleForElastiCache`). Run the same command again.
- **"insufficient capacity" in a zone:** small machine types sometimes sell out in one zone (2026-11-13:
  only `ap-south-1c` had space). There is a subnet in every zone, so RDS picks one with space on the next run.
  Valkey does not: if the error names the Valkey zone, pick another one and run again, for example
  `export TF_VAR_cache_az=ap-south-1a`.
- **Valkey stuck in `create-failed`:** every later plan (deploy AND destroy) stops with
  `unexpected state 'create-failed'`. Delete the broken cache by hand, then run the script again:
  `aws elasticache delete-replication-group --replication-group-id sevadesk-staging-cache` and
  `aws elasticache wait replication-group-deleted --replication-group-id sevadesk-staging-cache`.
- First time: about 20 minutes. CloudFront alone takes 5–15 minutes to reach every edge server.
- After `apply`, the script runs the demo seed as a one-off ECS task (`python -m app.modules.demo reset`),
  then checks `/api/v1/hello` (this commit) and `/api/v1/demo` (demo on and seeded).
  If the seed fails, it prints AWS's reason and the CloudWatch log stream to open.
- Done when it prints `staging is live: https://<id>.cloudfront.net`.
  HTTPS comes from CloudFront's free certificate (no domain needed). Browsers keep our `__Host-`
  cookies only over HTTPS, so log-in and the Chat Page work. The load balancer accepts traffic only
  from CloudFront.
- The AI: FakeAI by default (free). For the real Agent, see Part 4b.
- Logs: AWS console → CloudWatch → Log groups → `/ecs/sevadesk-staging`. The backend stream shows the
  Alembic migration lines before Uvicorn starts.

## Part 4 — Deploy from GitHub (with approval)

1. Actions → **aws-staging** → **Run workflow** → branch `main`, action `deploy`, image tag empty (= that commit).
2. The run waits with "Review deployments". Click it → **Approve and deploy**.
3. The log ends with `staging is live: https://<id>.cloudfront.net`.

GitHub deploys always use FakeAI: the OpenAI key is not stored in the GitHub environment.
The interview run (Part 4b) is done from the laptop.

## Part 4b — Interview run (Story 8.5)

Laptop, Git Bash, same three `export` lines as Part 3. About 1 hour, about $0.15.

1. **Images for the commit you want to show.** A push to `main` builds them. For a branch: push it, then
   Actions → **CI** → **Run workflow** → pick the branch. Wait until the `build` job is green (~25 min).
   It runs lint, test and e2e first (not the eval smoke set), then pushes the images. The tag is the
   branch's newest commit SHA:

   ```bash
   SHA="$(git rev-parse HEAD)"   # this commit must be pushed, and its CI run green
   docker manifest inspect ghcr.io/nithinmanayilghub/sevadesk-backend:$SHA > /dev/null && echo ok
   ```

   Fallback only: build them on the laptop (log in first: `docker login ghcr.io` with a GitHub token
   that has `write:packages`). An x86 laptop must emulate ARM64: slow, and with 8 GB of memory it ran
   out of memory (2026-12-18).

   ```bash
   docker buildx build --platform linux/arm64 --build-arg APP_VERSION=$SHA \
     -t ghcr.io/nithinmanayilghub/sevadesk-backend:$SHA --push backend
   docker buildx build --platform linux/arm64 \
     -t ghcr.io/nithinmanayilghub/sevadesk-frontend:$SHA --push frontend
   docker manifest inspect ghcr.io/nithinmanayilghub/sevadesk-backend:$SHA > /dev/null && echo ok
   ```

2. **Deploy with FakeAI** and run the E2E tests against AWS (PowerShell, in `frontend/`):

   ```bash
   infra/terraform/deploy.sh "$SHA"
   ```
   ```powershell
   $env:E2E_BASE_URL = 'https://<id>.cloudfront.net'; npx playwright test; Remove-Item Env:E2E_BASE_URL
   ```

3. **Switch to the real Agent** (OpenAI `gpt-6-luna`, like the demo). About 3–5 minutes: the backend and
   the worker restart (they share the AI settings), and the deploy runs the demo seed again, so the demo
   data starts fresh. Switch BEFORE the interview, never during it.
   The key goes to Secrets Manager; it is never printed or committed:

   ```bash
   export TF_VAR_ai_provider=openai
   read -rs TF_VAR_openai_api_key && export TF_VAR_openai_api_key   # paste the key, press Enter
   infra/terraform/deploy.sh "$SHA"
   ```

4. **Show the demo (UJ-4).** Use two WINDOWS side by side, not two tabs: a hidden tab does not poll, so
   it shows "Confirmed" only when you look at it again.
   - Left, a **private (incognito) window**: the landing page → the demo Chat Page → book. Private =
     no visitor cookie = a new chat. (In one chat the Agent books one job; a second request in the same
     chat goes to a person.)
   - Right: `/login` → "Demo log-in" → open the Booking Request → **Confirm**.
   - The left window shows "Confirmed" within 5 s (measured 2026-12-18: 3.4 s).

5. **Destroy** (Part 5), then `unset TF_VAR_ai_provider TF_VAR_openai_api_key`.

## Part 5 — Destroy (always, the same day)

Laptop (same three `export` lines as Part 3):

```bash
infra/terraform/destroy.sh
```

Or GitHub: Run workflow → action `destroy` → approve.

Destroy never needs the OpenAI key: it always passes `ai_provider=fake`. It takes 10–20 minutes
(CloudFront must be turned off on every edge server before AWS deletes it).

It ends with `clean: no billable staging resources` (exit 0). If it prints `LEFTOVER: ...` lines,
run `destroy.sh` again, or delete those resources in the console (region ap-south-1).
You can run the check alone at any time: `infra/terraform/check-clean.sh`.

## Part 6 — What it costs (ap-south-1, approximate)

| Part | Per hour |
|---|---|
| Load balancer | ~$0.03 |
| 3 Fargate tasks (ARM, 0.25 vCPU, 512 MB) | ~$0.03 |
| RDS db.t4g.micro + 20 GB | ~$0.025 |
| ElastiCache cache.t4g.micro | ~$0.02 |
| Public IPv4 addresses (ALB 2 + tasks 3) | ~$0.025 |
| CloudFront (an interview's traffic; the free tier is 1 TB and 10 million requests a month) | ~$0 |
| **Total** | **~$0.12 per hour** (~$3 per day — so always destroy) |

The state bucket, budget, and roles (bootstrap) cost about $0 per month.

## Part 7 — OpenAI spending limit

The interview's real Agent uses OpenAI. Set a monthly budget by hand:
platform.openai.com → **Settings → Limits** (project budget), for example $5.
The app's own monthly AI budget ($3, `AGENT_MONTHLY_BUDGET_USD`) counts in Valkey, and every
destroy deletes Valkey, so each new staging starts counting from 0. So on AWS the OpenAI dashboard
budget is the only cap that lasts.

## Safety notes

- The deployer role can build and destroy staging. It cannot create admins: every role it makes must carry
  the boundary `sevadesk-staging-boundary`: write to the `/ecs/sevadesk-staging` log group and read
  `sevadesk-staging/*` secrets in ap-south-1, nothing else. So even an escaped role cannot read other
  projects' secrets.
- Accepted risk: the account is shared, and the deployer can still change other projects' EC2/RDS/ECS
  resources in ap-south-1, and read their Secrets Manager secrets in ap-south-1. Use it only through
  these scripts, and only from the approved GitHub environment or your own laptop.
- The database password is in the Terraform state (S3 bucket: private, encrypted, versioned) and in
  Secrets Manager. It is never in git or in a log.
- The OpenAI key (interview mode only) is in the Terraform state and in Secrets Manager, like the
  database password. The worker and the backend can read it.
- Accepted risk: the load balancer accepts every CloudFront server (AWS's prefix list), so another AWS
  customer's CloudFront distribution could reach it and send any Host, Origin or X-Forwarded-For.
  Browser cookies stay bound to our CloudFront address, so that gives no one a log-in. A secret
  origin header would close it; it is not worth it for a stack that lives one hour.
- The deployer may change any CloudFront distribution in the account (CloudFront is global, so it has
  no Mumbai-only condition). Same accepted risk as above: use it only through these scripts.
- Traces and Langfuse are off on AWS (no collector, no Langfuse keys). JSON logs go to CloudWatch.
