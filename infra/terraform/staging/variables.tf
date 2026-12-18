# No defaults: deploy.sh / destroy.sh (or the GitHub workflow) always pass them.

variable "image_tag" {
  description = "Full git commit SHA. CI built and pushed the GHCR images with this tag."
  type        = string
}

variable "boundary_arn" {
  description = "ARN of the sevadesk-staging-boundary policy (bootstrap output). Every role made here must carry it."
  type        = string
}

variable "cache_az" {
  description = "Zone for the one Valkey node. Change it (TF_VAR_cache_az) if AWS says this zone has no capacity."
  type        = string
  default     = "ap-south-1c"
}

# Story 8.5: which AI the Agent uses on AWS.
#   fake   = FakeAI: free, the same answer every time. For the E2E run (its "fake-book" line).
#   openai = the real Agent on gpt-6-luna, like the demo and the evals. For the interview.
# Set it with TF_VAR_ai_provider. destroy.sh always passes "fake", so destroy needs no key.
variable "ai_provider" {
  description = "fake (E2E run, default) or openai (interview demo)."
  type        = string
  default     = "fake"
  validation {
    condition     = contains(["fake", "openai"], var.ai_provider)
    error_message = "ai_provider must be fake or openai."
  }
}

# Never in git: set TF_VAR_openai_api_key in the shell. Like the database password, it is stored in
# the Terraform state (private, encrypted S3 bucket) and in Secrets Manager.
variable "openai_api_key" {
  description = "OpenAI API key. Needed only when ai_provider = openai."
  type        = string
  default     = ""
  sensitive   = true # Terraform never prints it
  validation {
    condition     = var.ai_provider != "openai" || length(var.openai_api_key) > 0
    error_message = "ai_provider = openai needs TF_VAR_openai_api_key."
  }
}
