mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
}

run "custom_domain_tls_policy" {
  command = plan
  variables {
    viewer = { domain = "operations.example.org", zone_id = "Z11111111111" }
  }
  assert {
    condition     = aws_cloudfront_distribution.app.viewer_certificate[0].minimum_protocol_version == "TLSv1.2_2021"
    error_message = "A custom hostname must use the explicit TLS 1.2 viewer policy."
  }
}

mock_provider "random" {}
mock_provider "aws" {
  alias = "edge"
}

variables {
  budget_email = "operator@example.org"
  images = {
    engine    = "123456789012.dkr.ecr.us-east-1.amazonaws.com/agentreconcile/engine@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    agent     = "123456789012.dkr.ecr.us-east-1.amazonaws.com/agentreconcile/agent@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    dashboard = "123456789012.dkr.ecr.us-east-1.amazonaws.com/agentreconcile/dashboard@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
  }
}

run "private_data_and_authenticated_ingress" {
  command = plan

  assert {
    condition     = aws_lb.origin.internal && !aws_db_instance.app.publicly_accessible && aws_db_instance.app.storage_encrypted
    error_message = "The origin and database must be private, and database storage must be encrypted."
  }
  assert {
    condition     = aws_cloudfront_distribution.app.default_cache_behavior[0].viewer_protocol_policy == "https-only"
    error_message = "The application must accept HTTPS through CloudFront."
  }
  assert {
    condition     = aws_ecs_service.app.deployment_circuit_breaker[0].rollback && length(aws_subnet.private) == 2
    error_message = "Rolling deploys must support rollback and use a two-AZ network."
  }
}
