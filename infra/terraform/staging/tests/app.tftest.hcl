# Tests for the staging app part: ECS services, ALB routing, the execution role, logs.
# Fake AWS (mock provider): no AWS calls, no credentials.
mock_provider "aws" {
  override_during = plan
}

mock_provider "random" {
  override_during = plan
}

override_data {
  target = data.aws_availability_zones.available
  values = {
    names = ["ap-south-1a", "ap-south-1b", "ap-south-1c"]
  }
}

# Fixed values the checks below compare against (the fake's own values are unknown during plan).
override_resource {
  target          = aws_lb_target_group.frontend
  override_during = plan
  values = {
    arn = "arn:aws:elasticloadbalancing:ap-south-1:111122223333:targetgroup/sevadesk-staging-frontend/1"
  }
}

override_resource {
  target          = aws_lb_target_group.backend
  override_during = plan
  values = {
    arn = "arn:aws:elasticloadbalancing:ap-south-1:111122223333:targetgroup/sevadesk-staging-backend/2"
  }
}

override_resource {
  target          = aws_secretsmanager_secret.database_url
  override_during = plan
  values = {
    arn = "arn:aws:secretsmanager:ap-south-1:111122223333:secret:sevadesk-staging/database-url-AbCdEf"
  }
}

override_resource {
  target          = aws_elasticache_replication_group.main
  override_during = plan
  values = {
    primary_endpoint_address = "cache.example.internal"
  }
}

variables {
  image_tag    = "abc123"
  boundary_arn = "arn:aws:iam::111122223333:policy/sevadesk-staging-boundary"
}

# Behaviour: /api/* goes to FastAPI, everything else to Next.js (same rule as Caddy locally and on the demo).
run "api_goes_to_backend" {
  command = plan

  assert {
    condition     = contains(one(one(aws_lb_listener_rule.api.condition).path_pattern).values, "/api/*")
    error_message = "The listener rule must match /api/*."
  }
  assert {
    condition     = aws_lb_listener_rule.api.action[0].target_group_arn == aws_lb_target_group.backend.arn
    error_message = "/api/* must go to the backend target group."
  }
  assert {
    condition     = aws_lb_listener.http.default_action[0].target_group_arn == aws_lb_target_group.frontend.arn
    error_message = "Everything else must go to the frontend target group."
  }
}

# Behaviour: AWS runs the exact GHCR images CI built for this commit (no AWS-only build).
run "same_images_as_demo" {
  command = plan

  assert {
    condition     = jsondecode(aws_ecs_task_definition.backend.container_definitions)[0].image == "ghcr.io/nithinmanayilghub/sevadesk-backend:abc123"
    error_message = "The backend must run the GHCR backend image for this commit."
  }
  assert {
    condition     = jsondecode(aws_ecs_task_definition.worker.container_definitions)[0].image == "ghcr.io/nithinmanayilghub/sevadesk-backend:abc123"
    error_message = "The worker must run the same backend image."
  }
  assert {
    condition     = jsondecode(aws_ecs_task_definition.frontend.container_definitions)[0].image == "ghcr.io/nithinmanayilghub/sevadesk-frontend:abc123"
    error_message = "The frontend must run the GHCR frontend image for this commit."
  }
}

# Behaviour: the backend keeps the image's own start command (alembic upgrade head, then uvicorn),
# so migrations always run before the API starts. The worker only swaps the command.
run "backend_migrates_before_start" {
  command = plan

  assert {
    condition     = !contains(keys(jsondecode(aws_ecs_task_definition.backend.container_definitions)[0]), "command")
    error_message = "The backend must not override the image command (it runs the migration first)."
  }
  assert {
    condition     = jsondecode(aws_ecs_task_definition.worker.container_definitions)[0].command == ["saq", "app.worker.settings"]
    error_message = "The worker must run the SAQ worker command."
  }
}

# Behaviour: DATABASE_URL (it holds the password) comes from Secrets Manager, never as plain env.
run "secret_not_plain_env" {
  command = plan

  assert {
    condition     = jsondecode(aws_ecs_task_definition.backend.container_definitions)[0].secrets[0].name == "DATABASE_URL"
    error_message = "The backend must get DATABASE_URL from Secrets Manager."
  }
  assert {
    condition = alltrue([
      for td in [aws_ecs_task_definition.backend, aws_ecs_task_definition.worker] :
      !contains([for e in try(jsondecode(td.container_definitions)[0].environment, []) : e.name], "DATABASE_URL")
    ])
    error_message = "DATABASE_URL must never be a plain environment variable."
  }
}

# Behaviour: small, cheap ARM containers; Terraform waits until each service is healthy.
run "fargate_arm_small" {
  command = plan

  assert {
    condition = alltrue([
      for td in [aws_ecs_task_definition.frontend, aws_ecs_task_definition.backend, aws_ecs_task_definition.worker] :
      td.cpu == "256" && td.memory == "512" && one(td.runtime_platform).cpu_architecture == "ARM64"
    ])
    error_message = "Each task must be 0.25 vCPU, 512 MB, ARM64."
  }
  assert {
    condition = alltrue([
      for s in [aws_ecs_service.frontend, aws_ecs_service.backend, aws_ecs_service.worker] :
      s.wait_for_steady_state
    ])
    error_message = "Terraform must wait until every service is stable."
  }
}

# Behaviour: the role ECS uses to start containers carries the hard upper limit (permissions boundary).
run "task_role_is_bounded" {
  command = plan

  assert {
    condition     = aws_iam_role.task_exec.permissions_boundary == var.boundary_arn
    error_message = "The execution role must carry the boundary."
  }
}

# Behaviour: nothing blocks destroy, and logs do not pile up.
run "logs_expire_fast" {
  command = plan

  assert {
    condition     = aws_cloudwatch_log_group.main.retention_in_days == 1
    error_message = "Logs must be kept for 1 day only."
  }
  assert {
    condition     = aws_lb.main.enable_deletion_protection == false
    error_message = "The ALB must be deletable."
  }
}

# --- Story 8.5: CloudFront is the HTTPS front door ---
# Browsers keep our "__Host-" cookies only over HTTPS. CloudFront's default certificate gives
# https://<id>.cloudfront.net for free, with no domain name.
run "url_is_https_cloudfront" {
  command = plan

  override_resource {
    target          = aws_cloudfront_distribution.main
    override_during = plan
    values = {
      domain_name = "d111111abcdef8.cloudfront.net"
    }
  }

  assert {
    condition     = output.url == "https://d111111abcdef8.cloudfront.net"
    error_message = "The public URL must be the CloudFront HTTPS address."
  }
  assert {
    condition     = one(aws_cloudfront_distribution.main.viewer_certificate).cloudfront_default_certificate
    error_message = "Use CloudFront's free default certificate (no domain)."
  }
}

# The visitor's Host must reach the backend unchanged, or core/origin_guard.py refuses every write
# (Origin https://<id>.cloudfront.net vs Host <alb-name>). Managed-AllViewer forwards Host, cookies,
# headers and query strings. Nothing is cached: every page is per user.
run "cloudfront_forwards_viewer_host" {
  command = plan

  assert {
    condition     = one(aws_cloudfront_distribution.main.default_cache_behavior).origin_request_policy_id == "216adef6-5c7f-47e4-b989-5492eafa07d3"
    error_message = "CloudFront must forward everything from the viewer, Host included (Managed-AllViewer)."
  }
  assert {
    condition     = one(aws_cloudfront_distribution.main.default_cache_behavior).cache_policy_id == "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
    error_message = "CloudFront must not cache (Managed-CachingDisabled)."
  }
  assert {
    condition     = one(aws_cloudfront_distribution.main.default_cache_behavior).viewer_protocol_policy == "redirect-to-https"
    error_message = "Plain HTTP must redirect to HTTPS."
  }
  assert {
    condition     = length(one(aws_cloudfront_distribution.main.default_cache_behavior).allowed_methods) == 7
    error_message = "All 7 methods must pass (the API uses POST, PUT, PATCH, DELETE)."
  }
  assert {
    condition     = one(aws_cloudfront_distribution.main.origin).custom_origin_config[0].origin_protocol_policy == "http-only"
    error_message = "CloudFront talks to the ALB over HTTP (the ALB has no certificate)."
  }
}

# check-clean.sh finds the distribution by this comment.
run "cloudfront_found_by_check_clean" {
  command = plan

  assert {
    condition     = aws_cloudfront_distribution.main.comment == "sevadesk-staging"
    error_message = "The distribution's comment must be sevadesk-staging (check-clean.sh looks for it)."
  }
  assert {
    condition     = aws_cloudfront_distribution.main.price_class == "PriceClass_200"
    error_message = "PriceClass_200 includes India's edge locations."
  }
}

# --- Story 8.5: demo mode and the two AI modes ---
# APP_ENV=demo turns on "Demo log-in" and the demo Chat Page notice. TRUSTED_PROXY_HOPS=2: two
# proxies (CloudFront + ALB) append to X-Forwarded-For (core/client_ip.py).
run "demo_mode_on" {
  command = plan

  assert {
    condition = alltrue([
      for td in [aws_ecs_task_definition.backend, aws_ecs_task_definition.worker] :
      { for e in jsondecode(td.container_definitions)[0].environment : e.name => e.value }["APP_ENV"] == "demo"
    ])
    error_message = "Backend and worker must run with APP_ENV=demo."
  }
  assert {
    condition = alltrue([
      for td in [aws_ecs_task_definition.backend, aws_ecs_task_definition.worker] :
      { for e in jsondecode(td.container_definitions)[0].environment : e.name => e.value }["TRUSTED_PROXY_HOPS"] == "2"
    ])
    error_message = "Backend and worker must trust 2 proxy hops (CloudFront + ALB)."
  }
}

# Default: FakeAI. No key, no cost, no secret. The E2E run uses this mode (the "fake-book" line).
run "fake_needs_no_key" {
  command = plan

  assert {
    condition = (
      { for e in jsondecode(aws_ecs_task_definition.worker.container_definitions)[0].environment : e.name => e.value }["AI_PROVIDER"] == "fake"
      && { for e in jsondecode(aws_ecs_task_definition.worker.container_definitions)[0].environment : e.name => e.value }["AI_MODEL"] == "fake"
    )
    error_message = "The default AI must be FakeAI."
  }
  assert {
    condition     = length(aws_secretsmanager_secret.openai_api_key) == 0
    error_message = "Fake mode must not create the OpenAI key secret."
  }
}

# Interview mode: the real Agent on OpenAI. The key comes from Secrets Manager. The worker
# (the Agent) and the backend (the Owner Assistant, story 10.1) get it.
run "openai_key_from_secret" {
  command = plan

  variables {
    ai_provider    = "openai"
    openai_api_key = "sk-test"
  }

  override_resource {
    target          = aws_secretsmanager_secret.openai_api_key
    override_during = plan
    values = {
      arn = "arn:aws:secretsmanager:ap-south-1:111122223333:secret:sevadesk-staging/openai-api-key-AbCdEf"
    }
  }

  assert {
    condition     = { for e in jsondecode(aws_ecs_task_definition.worker.container_definitions)[0].environment : e.name => e.value }["AI_MODEL"] == "gpt-6-luna"
    error_message = "OpenAI mode must use gpt-6-luna (the demo's and the evals' model)."
  }
  assert {
    condition     = contains([for s in jsondecode(aws_ecs_task_definition.worker.container_definitions)[0].secrets : s.name], "OPENAI_API_KEY")
    error_message = "The worker must get OPENAI_API_KEY from Secrets Manager."
  }
  assert {
    condition     = !contains([for e in jsondecode(aws_ecs_task_definition.worker.container_definitions)[0].environment : e.name], "OPENAI_API_KEY")
    error_message = "OPENAI_API_KEY must never be a plain environment variable."
  }
  assert {
    condition     = contains([for s in jsondecode(aws_ecs_task_definition.backend.container_definitions)[0].secrets : s.name], "OPENAI_API_KEY")
    error_message = "The backend must get OPENAI_API_KEY from Secrets Manager (the Owner Assistant)."
  }
  assert {
    condition     = !contains([for e in jsondecode(aws_ecs_task_definition.backend.container_definitions)[0].environment : e.name], "OPENAI_API_KEY")
    error_message = "OPENAI_API_KEY must never be a plain environment variable."
  }
}

# OpenAI mode without a key: stop at plan time, before anything is built.
run "openai_without_key_refused" {
  command = plan

  variables {
    ai_provider = "openai"
  }

  expect_failures = [var.openai_api_key]
}

# deploy.sh runs the demo seed as a one-off ECS task (Story 8.5). It needs these three outputs.
run "seed_outputs" {
  command = plan

  override_resource {
    target          = aws_security_group.tasks
    override_during = plan
    values = {
      id = "sg-tasks"
    }
  }
  override_resource {
    target          = aws_subnet.public
    override_during = plan
    values = {
      id = "subnet-x"
    }
  }

  assert {
    condition     = output.cluster == "sevadesk-staging"
    error_message = "cluster must be the staging ECS cluster name."
  }
  assert {
    condition     = output.backend_task_definition == "sevadesk-staging-backend"
    error_message = "The seed runs on the backend task definition (same image, same DATABASE_URL)."
  }
  assert {
    condition     = output.seed_network == "awsvpcConfiguration={subnets=[subnet-x,subnet-x,subnet-x],securityGroups=[sg-tasks],assignPublicIp=ENABLED}"
    error_message = "seed_network must be the AWS CLI shorthand for the tasks' network."
  }
}
