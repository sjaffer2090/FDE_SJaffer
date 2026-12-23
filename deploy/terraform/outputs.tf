output "image_repository" {
  value = aws_ecr_repository.agent.repository_url
}

output "audit_bucket" {
  value = aws_s3_bucket.audit.bucket
}

output "audit_key_secret" {
  value = aws_secretsmanager_secret.audit_key.name
}
