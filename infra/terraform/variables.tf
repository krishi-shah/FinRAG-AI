variable "name" {
  type    = string
  default = "finrag"
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "image_tag" {
  description = "Image tag to deploy (the git SHA from CI)."
  type        = string
  default     = "latest"
}

variable "agent_model" {
  type    = string
  default = "anthropic.claude-opus-5-5"
}

variable "fallback_model" {
  type    = string
  default = "anthropic.claude-opus-4-8"
}

variable "judge_model" {
  type    = string
  default = "anthropic.claude-sonnet-5-5"
}

variable "sec_user_agent" {
  description = "Real contact for SEC EDGAR, for example 'Jane Doe jane@yourdomain.com'."
  type        = string
}

variable "ingest_tickers" {
  type    = list(string)
  default = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL"]
}

variable "ingest_schedule" {
  description = "When the ingestion task looks for new filings (EventBridge Scheduler expression, UTC)."
  type        = string
  default     = "cron(17 6 * * ? *)"
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.small"
}

variable "certificate_arn" {
  description = "ACM certificate for HTTPS on the load balancer. Leave empty for HTTP only (demo)."
  type        = string
  default     = ""
}

variable "allowed_cidrs" {
  description = "Who may reach the load balancer. Narrow this for a private demo."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "github_repository" {
  description = "owner/repo allowed to deploy through GitHub Actions OIDC."
  type        = string
  default     = "krishi-shah/FinRAG-AI"
}

variable "create_github_oidc_provider" {
  description = "Set false if the account already has the GitHub OIDC provider."
  type        = bool
  default     = true
}

variable "budget_email" {
  description = "Where AWS Budgets alerts go. Empty disables the budget."
  type        = string
  default     = ""
}

variable "monthly_budget_usd" {
  type    = number
  default = 75
}
