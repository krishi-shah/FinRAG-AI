output "url" {
  value = local.https ? "https://${aws_lb.main.dns_name}" : "http://${aws_lb.main.dns_name}"
}

output "ecr_api" {
  value = aws_ecr_repository.api.repository_url
}

output "ecr_ui" {
  value = aws_ecr_repository.ui.repository_url
}

output "cluster" {
  value = aws_ecs_cluster.main.name
}

output "private_subnets" {
  value = join(",", aws_subnet.private[*].id)
}

output "task_security_group" {
  value = aws_security_group.tasks.id
}

output "github_deploy_role_arn" {
  value = aws_iam_role.github_deploy.arn
}

output "langfuse_secret_arn" {
  value = aws_secretsmanager_secret.langfuse.arn
}
