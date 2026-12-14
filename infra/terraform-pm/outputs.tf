# Legacy compute has been retired. Do not expose released IPs or deleted DB endpoints.
output "legacy_compute_retired" {
  value = true
}

output "sns_topic_arn" {
  value = aws_sns_topic.scheduler_alerts.arn
}

output "app_log_group_name" {
  value = aws_cloudwatch_log_group.app.name
}

output "recovery_configuration_commit" {
  description = "Historical blueprint only; recreate from validated backups with fresh endpoints/private DB before enabling AWS."
  value       = "303b9b6"
}
