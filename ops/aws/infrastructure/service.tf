resource "aws_lb" "origin" {
  name                       = "${var.name}-origin"
  internal                   = true
  load_balancer_type         = "application"
  subnets                    = aws_subnet.private[*].id
  security_groups            = [aws_security_group.alb.id]
  idle_timeout               = 75
  drop_invalid_header_fields = true
}

resource "aws_lb_target_group" "dashboard" {
  name        = "${var.name}-ui"
  port        = 3000
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = aws_vpc.app.id
  health_check {
    path                = "/healthz"
    matcher             = "200"
    interval            = 20
    healthy_threshold   = 2
    unhealthy_threshold = 2
  }
}

resource "aws_lb_listener" "origin" {
  load_balancer_arn = aws_lb.origin.arn
  port              = 80
  protocol          = "HTTP"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.dashboard.arn
  }
}

resource "aws_cloudfront_vpc_origin" "app" {
  depends_on = [aws_internet_gateway.app, aws_lb_listener.origin, aws_vpc_security_group_ingress_rule.cloudfront]
  vpc_origin_endpoint_config {
    name                   = var.name
    arn                    = aws_lb.origin.arn
    http_port              = 80
    https_port             = 443
    origin_protocol_policy = "http-only"
    origin_ssl_protocols {
      items    = ["TLSv1.2"]
      quantity = 1
    }
  }
}

data "aws_cloudfront_cache_policy" "disabled" { name = "Managed-CachingDisabled" }
data "aws_cloudfront_origin_request_policy" "viewer" { name = "Managed-AllViewer" }

resource "aws_acm_certificate" "viewer" {
  count             = var.viewer == null ? 0 : 1
  provider          = aws.edge
  domain_name       = var.viewer.domain
  validation_method = "DNS"
  lifecycle { create_before_destroy = true }
}

resource "aws_route53_record" "certificate" {
  count   = var.viewer == null ? 0 : 1
  zone_id = var.viewer.zone_id
  name    = one(aws_acm_certificate.viewer[0].domain_validation_options).resource_record_name
  type    = one(aws_acm_certificate.viewer[0].domain_validation_options).resource_record_type
  records = [one(aws_acm_certificate.viewer[0].domain_validation_options).resource_record_value]
  ttl     = 60
}

resource "aws_acm_certificate_validation" "viewer" {
  count                   = var.viewer == null ? 0 : 1
  provider                = aws.edge
  certificate_arn         = aws_acm_certificate.viewer[0].arn
  validation_record_fqdns = [aws_route53_record.certificate[0].fqdn]
}

resource "aws_cloudfront_distribution" "app" {
  enabled         = true
  comment         = var.name
  is_ipv6_enabled = true
  price_class     = "PriceClass_100"
  aliases         = var.viewer == null ? [] : [var.viewer.domain]
  origin {
    domain_name                 = aws_lb.origin.dns_name
    origin_id                   = "private-dashboard"
    connection_attempts         = 1
    connection_timeout          = 3
    response_completion_timeout = 65
    vpc_origin_config {
      vpc_origin_id       = aws_cloudfront_vpc_origin.app.id
      origin_read_timeout = 60
    }
  }
  default_cache_behavior {
    target_origin_id         = "private-dashboard"
    viewer_protocol_policy   = "https-only"
    allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "PATCH", "POST", "DELETE"]
    cached_methods           = ["GET", "HEAD"]
    cache_policy_id          = data.aws_cloudfront_cache_policy.disabled.id
    origin_request_policy_id = data.aws_cloudfront_origin_request_policy.viewer.id
    compress                 = true
  }
  restrictions {
    geo_restriction { restriction_type = "none" }
  }
  viewer_certificate {
    cloudfront_default_certificate = var.viewer == null
    acm_certificate_arn            = try(aws_acm_certificate_validation.viewer[0].certificate_arn, null)
    ssl_support_method             = var.viewer == null ? null : "sni-only"
    minimum_protocol_version       = var.viewer == null ? null : "TLSv1.2_2021"
  }
}

resource "aws_route53_record" "viewer" {
  for_each = var.viewer == null ? toset([]) : toset(["A", "AAAA"])
  zone_id  = var.viewer.zone_id
  name     = var.viewer.domain
  type     = each.value
  alias {
    name                   = aws_cloudfront_distribution.app.domain_name
    zone_id                = aws_cloudfront_distribution.app.hosted_zone_id
    evaluate_target_health = false
  }
}

resource "random_password" "secret" {
  for_each = toset(["database", "operator", "live", "engine"])
  length   = 40
  special  = false
}

resource "aws_secretsmanager_secret" "runtime" {
  name                    = "${var.name}/runtime"
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret_version" "runtime" {
  secret_id = aws_secretsmanager_secret.runtime.id
  secret_string = jsonencode({
    database      = random_password.secret["database"].result
    operator      = random_password.secret["operator"].result
    live          = random_password.secret["live"].result
    engine        = random_password.secret["engine"].result
    engine_tokens = "operator=${random_password.secret["engine"].result}"
  })
}

locals {
  target = coalesce(var.target, {
    cluster      = local.ecs_cluster
    service      = local.service
    alb_suffix   = aws_lb.origin.arn_suffix
    target_group = aws_lb_target_group.dashboard.arn
    log_group    = aws_cloudwatch_log_group.app.name
  })
  ecs_assume = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole",
      Condition = { StringEquals = { "aws:SourceAccount" = local.account } }
    }]
  })
  admin_secret = aws_db_instance.app.master_user_secret[0].secret_arn
  runtime      = aws_secretsmanager_secret.runtime.arn
  repositories = [
    for image in values(var.images) :
    "arn:${local.partition}:ecr:${var.region}:${local.account}:repository/${split("@", split(".amazonaws.com/", image)[1])[0]}"
  ]
}

resource "aws_iam_role" "execution" {
  name               = "${var.name}-execution"
  assume_role_policy = local.ecs_assume
}

resource "aws_iam_role_policy" "execution" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = "*" },
      { Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer"],
      Resource = local.repositories },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = "${aws_cloudwatch_log_group.app.arn}:log-stream:*" },
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = [local.runtime, local.admin_secret] },
    ]
  })
}

resource "aws_iam_role" "task" {
  name               = "${var.name}-collector"
  assume_role_policy = local.ecs_assume
}

resource "aws_iam_role_policy" "task" {
  role = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["bedrock:InvokeModel"],
      Resource = "arn:${local.partition}:bedrock:${var.region}::foundation-model/${var.bedrock_model}" },
      { Effect = "Allow", Action = ["ecs:DescribeServices"],
      Resource = "arn:${local.partition}:ecs:${var.region}:${local.account}:service/${local.target.cluster}/${local.target.service}" },
      { Effect = "Allow", Action = ["cloudwatch:GetMetricData", "elasticloadbalancing:DescribeTargetHealth"], Resource = "*" },
      { Effect = "Allow", Action = ["logs:FilterLogEvents"],
      Resource = "arn:${local.partition}:logs:${var.region}:${local.account}:log-group:${local.target.log_group}:*" },
    ]
  })
}

resource "aws_ecs_cluster" "app" {
  name = local.ecs_cluster
}

locals {
  db_env = {
    AR_LIVE_DB_HOST        = aws_db_instance.app.address
    AR_LIVE_DB_NAME        = local.db_name
    AR_LIVE_DB_USER        = local.db_user
    AR_LIVE_DB_SSLMODE     = "verify-full"
    AR_LIVE_DB_SSLROOTCERT = "/app/rds-ca.pem"
  }
  after_db  = [{ containerName = "db-init", condition = "SUCCESS" }]
  after_api = [{ containerName = "agent", condition = "HEALTHY" }]
  containers = {
    "db-init" = {
      image     = var.images.agent
      essential = false
      command   = ["python", "-m", "agentreconcile.db_init"]
      env       = merge(local.db_env, { AR_DB_ADMIN_USER = "ar_admin" })
      secrets = {
        AR_LIVE_DB_PASSWORD  = "${local.runtime}:database::"
        AR_DB_ADMIN_PASSWORD = "${local.admin_secret}:password::"
      }
    }
    engine = {
      image     = var.images.engine
      essential = true
      depends   = local.after_db
      env = {
        AR_BIND    = "127.0.0.1"
        AR_DB_URL  = "jdbc:postgresql://${aws_db_instance.app.address}:5432/${local.db_name}?sslmode=verify-full&sslrootcert=/app/rds-ca.pem&connectTimeout=5&socketTimeout=10"
        AR_DB_USER = local.db_user
      }
      secrets = {
        AR_TOKENS      = "${local.runtime}:engine_tokens::"
        AR_DB_PASSWORD = "${local.runtime}:database::"
      }
    }
    agent = {
      image     = var.images.agent
      essential = true
      depends   = local.after_db
      command   = ["python", "-m", "uvicorn", "agentreconcile.incident_api:app", "--host", "127.0.0.1", "--port", "8090"]
      health    = ["CMD", "python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8090/health', timeout=2)"]
      env = merge(local.db_env, {
        AR_ENGINE_URL        = "http://127.0.0.1:8080"
        AWS_REGION           = var.region
        AR_LIVE_PROVIDER     = "bedrock"
        AR_LIVE_MODEL        = var.bedrock_model
        AR_LIVE_TELEMETRY    = "cloudwatch"
        AR_LIVE_ECS_CLUSTER  = local.target.cluster
        AR_LIVE_ECS_SERVICE  = local.target.service
        AR_LIVE_ALB_SUFFIX   = local.target.alb_suffix
        AR_LIVE_TARGET_GROUP = local.target.target_group
        AR_LIVE_LOG_GROUP    = local.target.log_group
      })
      secrets = {
        AR_TOKEN            = "${local.runtime}:engine::"
        AR_LIVE_TOKEN       = "${local.runtime}:live::"
        AR_LIVE_DB_PASSWORD = "${local.runtime}:database::"
      }
    }
    dashboard = {
      image     = var.images.dashboard
      essential = true
      depends   = local.after_api
      port      = 3000
      health    = ["CMD", "node", "-e", "fetch('http://127.0.0.1:3000/healthz').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]
      env = {
        AR_PRODUCT_MODE = "live"
        AR_AGENT_URL    = "http://127.0.0.1:8090"
      }
      secrets = {
        AR_UI_PASSWORD = "${local.runtime}:operator::"
        AR_LIVE_TOKEN  = "${local.runtime}:live::"
      }
    }
  }
}

resource "aws_ecs_task_definition" "app" {
  family                   = var.name
  cpu                      = "1024"
  memory                   = "2048"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([for name, container in local.containers : merge({
    name        = name
    image       = container.image
    essential   = container.essential
    environment = [for name, value in container.env : { name = name, value = value }]
    secrets     = [for name, arn in container.secrets : { name = name, valueFrom = arn }]
    logConfiguration = { logDriver = "awslogs", options = {
      "awslogs-group"         = aws_cloudwatch_log_group.app.name, "awslogs-region" = var.region,
      "awslogs-stream-prefix" = name, mode = "non-blocking", "max-buffer-size" = "5m"
    } }
    },
    try({ command = container.command }, {}),
    try({ dependsOn = container.depends }, {}),
    try({ portMappings = [{ containerPort = container.port, protocol = "tcp" }] }, {}),
    try({ healthCheck = { command = container.health, interval = 20, timeout = 4, retries = 3, startPeriod = 60 } }, {}),
  )])
}

resource "aws_ecs_service" "app" {
  depends_on = [
    aws_lb_listener.origin, aws_iam_role_policy.task, aws_iam_role_policy.execution,
    aws_secretsmanager_secret_version.runtime, aws_route_table_association.public,
  ]
  name                               = local.service
  cluster                            = aws_ecs_cluster.app.id
  task_definition                    = aws_ecs_task_definition.app.arn
  desired_count                      = var.desired_count
  launch_type                        = "FARGATE"
  platform_version                   = "1.4.0"
  health_check_grace_period_seconds  = 120
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200
  wait_for_steady_state              = true
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.task.id]
    assign_public_ip = true
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.dashboard.arn
    container_name   = "dashboard"
    container_port   = 3000
  }
}

output "url" {
  value = "https://${var.viewer == null ? aws_cloudfront_distribution.app.domain_name : var.viewer.domain}"
}

output "runtime_secret_arn" {
  description = "Retrieve the operator password from Secrets Manager using an authorized identity."
  value       = aws_secretsmanager_secret.runtime.arn
}
