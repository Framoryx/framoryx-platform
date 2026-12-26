output "db_endpoint" {
  description = "Endpoint privado PostgreSQL."
  value       = aws_db_instance.database.endpoint
}

output "db_secret_arn" {
  description = "ARN do segredo gerenciado pelo RDS para a credencial administrativa."
  value       = aws_db_instance.database.master_user_secret[0].secret_arn
}

output "mq_arn" {
  description = "ARN do broker RabbitMQ."
  value       = aws_mq_broker.broker.arn
}

output "mq_endpoints" {
  description = "Endpoints AMQPS do broker."
  value       = flatten([for instance in aws_mq_broker.broker.instances : instance.endpoints])
}

output "bucket_names" {
  description = "Buckets de originais e arquivos de extração."
  value       = { for purpose, bucket in aws_s3_bucket.objects : purpose => bucket.id }
}

output "ecr_repository_urls" {
  description = "URLs dos repositórios ECR solicitados."
  value       = { for name, repository in aws_ecr_repository.images : name => repository.repository_url }
}

output "object_key_arn" {
  description = "Chave KMS dos buckets de originais e ZIPs."
  value       = aws_kms_key.objects.arn
}
