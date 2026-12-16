resource "aws_ecs_cluster" "main" {
  name = var.name
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_cloudwatch_log_group" "app" {
  name              = "/ecs/${var.name}"
  retention_in_days = 30
}

locals {
  api_image = "${aws_ecr_repository.api.repository_url}:${var.image_tag}"
  ui_image  = "${aws_ecr_repository.ui.repository_url}:${var.image_tag}"
  db_secret = aws_db_instance.main.master_user_secret[0].secret_arn

  app_environment = [
    { name = "FINRAG_DB_HOST", value = aws_db_instance.main.address },
    { name = "FINRAG_DB_NAME", value = "finrag" },
    { name = "FINRAG_AWS_REGION", value = var.region },
    { name = "FINRAG_AGENT_MODEL", value = var.agent_model },
    { name = "FINRAG_FALLBACK_MODEL", value = var.fallback_model },
    { name = "FINRAG_JUDGE_MODEL", value = var.judge_model },
    { name = "FINRAG_SEC_USER_AGENT", value = var.sec_user_agent },
    { name = "FINRAG_RAW_CACHE_DIR", value = "/tmp/finrag-raw" },
    { name = "FINRAG_CHECKPOINTER", value = "postgres" },
    { name = "FINRAG_RELEASE", value = var.image_tag },
  ]

  # RDS managed secret is JSON with username and password keys.
  app_secrets = [
    { name = "FINRAG_DB_USER", valueFrom = "${local.db_secret}:username::" },
    { name = "FINRAG_DB_PASSWORD", valueFrom = "${local.db_secret}:password::" },
    { name = "FINRAG_LANGFUSE_PUBLIC_KEY", valueFrom = "${aws_secretsmanager_secret.langfuse.arn}:public_key::" },
    { name = "FINRAG_LANGFUSE_SECRET_KEY", valueFrom = "${aws_secretsmanager_secret.langfuse.arn}:secret_key::" },
  ]

  log_config = {
    logDriver = "awslogs"
    options = {
      awslogs-group         = aws_cloudwatch_log_group.app.name
      awslogs-region        = var.region
      awslogs-stream-prefix = "app"
    }
  }
}

resource "aws_ecs_task_definition" "api" {
  family                   = "${var.name}-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 2048
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  runtime_platform {
    cpu_architecture        = "X86_64"
    operating_system_family = "LINUX"
  }
  container_definitions = jsonencode([{
    name             = "api"
    image            = local.api_image
    essential        = true
    portMappings     = [{ containerPort = 8000, protocol = "tcp" }]
    environment      = local.app_environment
    secrets          = local.app_secrets
    logConfiguration = local.log_config
  }])
}

resource "aws_ecs_task_definition" "ui" {
  family                   = "${var.name}-ui"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.execution.arn
  container_definitions = jsonencode([{
    name         = "ui"
    image        = local.ui_image
    essential    = true
    portMappings = [{ containerPort = 8501, protocol = "tcp" }]
    # The UI calls the API through the load balancer, which routes /ask and /feedback to the API service.
    environment      = [{ name = "FINRAG_API_URL", value = "http://${aws_lb.main.dns_name}" }]
    logConfiguration = local.log_config
  }])
}

# One off tasks share the API image with a different command.
resource "aws_ecs_task_definition" "migrate" {
  family                   = "${var.name}-migrate"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  container_definitions = jsonencode([{
    name             = "migrate"
    image            = local.api_image
    essential        = true
    command          = ["alembic", "upgrade", "head"]
    environment      = local.app_environment
    secrets          = local.app_secrets
    logConfiguration = local.log_config
  }])
}

resource "aws_ecs_task_definition" "ingest" {
  family                   = "${var.name}-ingest"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 4096
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  ephemeral_storage { size_in_gib = 30 }
  container_definitions = jsonencode([{
    name             = "ingest"
    image            = local.api_image
    essential        = true
    command          = concat(["finrag-ingest", "edgar", "--limit", "6", "--tickers"], var.ingest_tickers)
    environment      = local.app_environment
    secrets          = local.app_secrets
    logConfiguration = local.log_config
  }])
}

resource "aws_ecs_service" "api" {
  name            = "${var.name}-api"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.api.arn
  desired_count   = 1
  launch_type     = "FARGATE"
  network_configuration {
    subnets         = aws_subnet.private[*].id
    security_groups = [aws_security_group.tasks.id]
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.api.arn
    container_name   = "api"
    container_port   = 8000
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  # CI registers new task definition revisions on deploy; autoscaling owns the count.
  lifecycle {
    ignore_changes = [task_definition, desired_count]
  }
  depends_on = [aws_lb_listener.http]
}

resource "aws_ecs_service" "ui" {
  name            = "${var.name}-ui"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.ui.arn
  desired_count   = 1
  launch_type     = "FARGATE"
  network_configuration {
    subnets         = aws_subnet.private[*].id
    security_groups = [aws_security_group.tasks.id]
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.ui.arn
    container_name   = "ui"
    container_port   = 8501
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  # CI registers new task definition revisions on deploy; autoscaling owns the count.
  lifecycle {
    ignore_changes = [task_definition, desired_count]
  }
  depends_on = [aws_lb_listener.http]
}

resource "aws_appautoscaling_target" "api" {
  service_namespace  = "ecs"
  resource_id        = "service/${aws_ecs_cluster.main.name}/${aws_ecs_service.api.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  min_capacity       = 1
  max_capacity       = 4
}

resource "aws_appautoscaling_policy" "api_cpu" {
  name               = "${var.name}-api-cpu"
  service_namespace  = aws_appautoscaling_target.api.service_namespace
  resource_id        = aws_appautoscaling_target.api.resource_id
  scalable_dimension = aws_appautoscaling_target.api.scalable_dimension
  policy_type        = "TargetTrackingScaling"
  target_tracking_scaling_policy_configuration {
    target_value = 60
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }
}
