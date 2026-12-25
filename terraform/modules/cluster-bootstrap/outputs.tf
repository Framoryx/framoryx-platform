output "role_arn" {
  value = aws_iam_role.executor.arn
}

output "project_name" {
  value = aws_codebuild_project.executor.name
}

output "grafana_secret_arn" {
  value = aws_secretsmanager_secret.grafana.arn
}

output "github_secret_arn" {
  value = aws_secretsmanager_secret.github.arn
}

output "grafana_api_secret_arn" {
  value = aws_secretsmanager_secret.grafana_api.arn
}
