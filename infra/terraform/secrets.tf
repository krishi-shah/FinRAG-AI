# Langfuse keys. Terraform creates the secret; put the values in once, out of band:
#   aws secretsmanager put-secret-value --secret-id finrag/langfuse \
#     --secret-string '{"public_key":"pk-lf-...","secret_key":"sk-lf-..."}'
resource "aws_secretsmanager_secret" "langfuse" {
  name                    = "${var.name}/langfuse"
  recovery_window_in_days = 0
}

# An initial empty version so ECS can start tasks before Langfuse is configured (tracing stays off).
resource "aws_secretsmanager_secret_version" "langfuse_initial" {
  secret_id     = aws_secretsmanager_secret.langfuse.id
  secret_string = jsonencode({ public_key = "", secret_key = "" })
  lifecycle {
    ignore_changes = [secret_string]
  }
}
