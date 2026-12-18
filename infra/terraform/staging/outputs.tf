# deploy.sh reads this with "terraform output -raw url" and checks /api/v1/hello on it.
# CloudFront's HTTPS address (cdn.tf): browsers keep our "__Host-" cookies only over HTTPS.
output "url" {
  description = "Public staging address: HTTPS through CloudFront."
  value       = "https://${aws_cloudfront_distribution.main.domain_name}"
}

# deploy.sh runs the demo seed as a one-off task with these (Story 8.5): the same cluster, the
# backend's recipe (image + DATABASE_URL), and the same network as the services.
output "cluster" {
  description = "ECS cluster name."
  value       = aws_ecs_cluster.main.name
}

output "backend_task_definition" {
  description = "Backend task definition family (the newest revision is used)."
  value       = aws_ecs_task_definition.backend.family
}

output "seed_network" {
  description = "--network-configuration for aws ecs run-task (AWS CLI shorthand)."
  value       = "awsvpcConfiguration={subnets=[${join(",", aws_subnet.public[*].id)}],securityGroups=[${aws_security_group.tasks.id}],assignPublicIp=ENABLED}"
}
