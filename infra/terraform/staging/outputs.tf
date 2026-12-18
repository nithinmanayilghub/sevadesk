# deploy.sh reads this with "terraform output -raw url" and checks /api/v1/hello on it.
# CloudFront's HTTPS address (cdn.tf): browsers keep our "__Host-" cookies only over HTTPS.
output "url" {
  description = "Public staging address: HTTPS through CloudFront."
  value       = "https://${aws_cloudfront_distribution.main.domain_name}"
}
