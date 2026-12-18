#!/usr/bin/env bash
# Creates (or updates) AWS staging with one version of SevaDesk. Usage: deploy.sh <image-tag>
# The tag is the full git commit SHA; GHCR images with that tag must already exist.
#
# Needs (environment variables, from the bootstrap outputs; never written in git):
#   TF_STATE_BUCKET       the S3 bucket that holds Terraform's state
#   TF_VAR_boundary_arn   the permissions boundary every staging role must carry
#   AWS credentials       laptop: AWS_PROFILE=sevadesk-staging; CI: the OIDC role
# Optional (Story 8.5): TF_VAR_ai_provider=openai and TF_VAR_openai_api_key for the real Agent.
# Default: FakeAI (free).
#
# Steps:
#   1. init   connect Terraform to the shared state in S3
#   2. apply  build or update everything; waits until every service is healthy (~20 min the first time)
#             (the backend image runs the database migrations before it starts)
#   3. seed   reset the demo Businesses, in a one-off task (Story 8.2 command, AR-20)
#   4. check  the public page answers with THIS commit, and the demo is on and seeded
set -euo pipefail

if [ $# -lt 1 ] || [ -z "$1" ]; then
  echo "usage: deploy.sh <image-tag>" >&2
  exit 2
fi
IMAGE_TAG="$1"

# Stop early, before anything runs, if a needed value is missing.
for name in TF_STATE_BUCKET TF_VAR_boundary_arn; do
  if [ -z "${!name:-}" ]; then
    echo "missing environment variable $name (see infra/terraform/README.md)" >&2
    exit 2
  fi
done

export AWS_REGION="${AWS_REGION:-ap-south-1}"
# Git Bash on Windows turns arguments that start with / into Windows paths. Turn that off.
export MSYS_NO_PATHCONV=1

# Run next to the staging/ folder, wherever this script is called from.
cd "$(dirname "$0")"

# Run the AWS CLI and drop the \r that the Windows AWS CLI puts at each line end
# (with it, "0\r" would never equal "0").
aws_text() {
  local answer
  answer="$(aws "$@" --output text)"
  printf '%s' "${answer//$'\r'/}"
}

# 1. Connect to the shared state.
terraform -chdir=staging init -input=false -backend-config=bucket="$TF_STATE_BUCKET"

# 2. Build or update. If this fails, set -e stops the script here (exit 1).
terraform -chdir=staging apply -auto-approve -input=false -var image_tag="$IMAGE_TAG"

# 3. Seed the demo. A one-off task: the backend's recipe (same image, same DATABASE_URL), but it
#    runs the demo command instead of the API, then stops. It runs after apply, so the backend has
#    already migrated the database.
cluster="$(terraform -chdir=staging output -raw cluster)"
task_definition="$(terraform -chdir=staging output -raw backend_task_definition)"
network="$(terraform -chdir=staging output -raw seed_network)"
seed_command='{"containerOverrides":[{"name":"backend","command":["python","-m","app.modules.demo","reset"]}]}'

# The answer is the task's ARN (its AWS address), or, if AWS could not start it, AWS's reason.
task="$(aws_text ecs run-task --cluster "$cluster" --task-definition "$task_definition" \
  --launch-type FARGATE --network-configuration "$network" --overrides "$seed_command" \
  --query 'tasks[0].taskArn||failures[0].reason')"
if [[ "$task" != arn:* ]]; then
  echo "demo seed did not start: $task" >&2
  exit 1
fi

# Wait until it stops (AWS checks every 6 s, for at most 10 minutes), then read how it ended.
aws ecs wait tasks-stopped --cluster "$cluster" --tasks "$task"
ended="$(aws_text ecs describe-tasks --cluster "$cluster" --tasks "$task" \
  --query 'tasks[0].[containers[0].exitCode,stoppedReason]')"
# "<exit code><TAB><reason>". The exit code is "None" if the container never ran (e.g. image pull failed).
IFS=$'\t' read -r exit_code reason <<<"$ended"
if [ "$exit_code" != "0" ]; then
  echo "demo seed failed (exit code $exit_code): $reason" >&2
  echo "Logs: CloudWatch -> /ecs/sevadesk-staging -> backend/backend/${task##*/}" >&2
  exit 1
fi

# 4. Check the live page. A new CloudFront address can take a few minutes to work, so retry (~5 min).
url="$(terraform -chdir=staging output -raw url)"
hello="$(curl -fsS --retry 30 --retry-delay 10 --retry-all-errors "$url/api/v1/hello")"

# The answer must contain "version": "<IMAGE_TAG>" (any spacing).
if ! grep -Eq "\"version\"[[:space:]]*:[[:space:]]*\"$IMAGE_TAG\"" <<<"$hello"; then
  echo "wrong version: expected $IMAGE_TAG, the page said: $hello" >&2
  exit 1
fi

# The demo must be on (APP_ENV=demo) AND seeded (it has a Chat Page slug, not null).
demo="$(curl -fsS "$url/api/v1/demo")"
if ! grep -Eq "\"enabled\"[[:space:]]*:[[:space:]]*true" <<<"$demo" ||
  ! grep -Eq "\"chat_slug\"[[:space:]]*:[[:space:]]*\"" <<<"$demo"; then
  echo "the demo is off or not seeded, the page said: $demo" >&2
  exit 1
fi

echo "staging is live: $url"
echo "It costs money every hour. When you are done, run: infra/terraform/destroy.sh"
