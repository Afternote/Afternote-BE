# Shared NCP alert destination and 14-day historical logs. Legacy paid alarms/dashboard retired.
# --- App logs (docker awslogs) ---

resource "aws_cloudwatch_log_group" "app" {
  name              = "/${var.project_name}/app"
  retention_in_days = 14

  tags = {
    Name = "${var.project_name}-app-logs"
  }
}

# Shared SNS used by the active NCP controller; preserve this topic/subscription.

resource "aws_sns_topic" "scheduler_alerts" {
  name = "${var.project_name}-scheduler-alerts"
}

resource "aws_sns_topic_subscription" "scheduler_alerts_email" {
  topic_arn = aws_sns_topic.scheduler_alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_cloudwatch_log_group" "stop_lambda" {
  name              = "/aws/lambda/${var.project_name}-stop-env"
  retention_in_days = 14
}

resource "aws_cloudwatch_log_group" "start_lambda" {
  name              = "/aws/lambda/${var.project_name}-start-env"
  retention_in_days = 14
}
