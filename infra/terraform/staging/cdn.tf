# The HTTPS front door (Story 8.5): CloudFront in front of the ALB.
#
#   browser --HTTPS--> CloudFront (https://<id>.cloudfront.net) --HTTP--> ALB --> frontend / backend
#
# Why: both our cookies start with "__Host-", and a browser keeps such a cookie only over HTTPS.
# Staging has no domain name, so the ALB cannot get a certificate. CloudFront's own address comes
# with a free certificate. It also costs about $0 for an interview's traffic.
# CloudFront is a CDN (servers around the world that sit in front of a site). Here it caches
# nothing: it only adds HTTPS.

# Two AWS-managed policies. Their IDs are fixed by AWS and the same in every account
# (AWS docs: "Use managed cache policies" / "Use managed origin request policies").
locals {
  # Managed-CachingDisabled: never cache. Every page and API answer is for one logged-in person.
  cache_policy_caching_disabled = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
  # Managed-AllViewer: forward EVERYTHING from the viewer to the ALB: cookies, query strings,
  # headers, and the Host. The Host matters: core/origin_guard.py compares Origin
  # (https://<id>.cloudfront.net) with Host. With the ALB's own name as Host, every
  # POST/PUT/PATCH/DELETE would get 403.
  origin_request_policy_all_viewer = "216adef6-5c7f-47e4-b989-5492eafa07d3"
}

resource "aws_cloudfront_distribution" "main" {
  enabled = true
  comment = "sevadesk-staging" # check-clean.sh finds leftovers by this comment
  # PriceClass_200 includes India's edge locations (PriceClass_100 is only North America and Europe).
  price_class = "PriceClass_200"

  origin {
    origin_id   = "alb"
    domain_name = aws_lb.main.dns_name
    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "http-only" # the ALB has no certificate; this hop stays inside AWS's network
      origin_ssl_protocols   = ["TLSv1.2"] # required by the API; unused with http-only
    }
  }

  default_cache_behavior {
    target_origin_id         = "alb"
    viewer_protocol_policy   = "redirect-to-https"
    allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods           = ["GET", "HEAD"] # required by the API; nothing is cached (policy above)
    cache_policy_id          = local.cache_policy_caching_disabled
    origin_request_policy_id = local.origin_request_policy_all_viewer
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  # The free *.cloudfront.net certificate.
  viewer_certificate {
    cloudfront_default_certificate = true
  }
}
