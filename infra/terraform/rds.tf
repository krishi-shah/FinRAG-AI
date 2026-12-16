# PostgreSQL 16 with pgvector (the migration runs CREATE EXTENSION vector).
# RDS manages the master password in Secrets Manager; tasks read it from there.

resource "aws_db_subnet_group" "main" {
  name       = var.name
  subnet_ids = aws_subnet.private[*].id
}

resource "aws_db_parameter_group" "pg16" {
  name   = "${var.name}-pg16"
  family = "postgres16"
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
}

resource "aws_db_instance" "main" {
  identifier                   = var.name
  engine                       = "postgres"
  engine_version               = "16"
  instance_class               = var.db_instance_class
  allocated_storage            = 20
  max_allocated_storage        = 100
  storage_type                 = "gp3"
  storage_encrypted            = true
  db_name                      = "finrag"
  username                     = "finrag"
  manage_master_user_password  = true
  db_subnet_group_name         = aws_db_subnet_group.main.name
  vpc_security_group_ids       = [aws_security_group.db.id]
  parameter_group_name         = aws_db_parameter_group.pg16.name
  backup_retention_period      = 7
  performance_insights_enabled = true
  deletion_protection          = false # a demo stack; set true for anything you care about
  skip_final_snapshot          = true
  auto_minor_version_upgrade   = true
  copy_tags_to_snapshot        = true
  publicly_accessible          = false
  apply_immediately            = true
}
