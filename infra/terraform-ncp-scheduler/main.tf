locals {
  name = "${var.project_name}-ncp-env"
}

data "archive_file" "controller" {
  type        = "zip"
  source_file = "${path.module}/lambda/handler.py"
  output_path = "${path.module}/.build/controller.zip"
}

resource "aws_cloudwatch_log_group" "controller" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = 14
}

resource "aws_lambda_function" "controller" {
  function_name    = local.name
  role             = aws_iam_role.controller.arn
  handler          = "handler.handler"
  runtime          = "python3.12"
  timeout          = 840
  memory_size      = 128
  filename         = data.archive_file.controller.output_path
  source_code_hash = data.archive_file.controller.output_base64sha256
  # Not attached to an AWS VPC: public NCP API calls need no AWS NAT Gateway.
  environment {
    variables = {
      CONTROL_ENABLED       = tostring(var.enabled)
      NCP_APP_INSTANCE_ID   = var.ncp_app_instance_id
      NCP_DB_INSTANCE_ID    = var.ncp_db_instance_id
      APP_PUBLIC_IP         = var.ncp_app_public_ip
      APP_HEALTH_URL        = var.app_health_url
      CREDENTIALS_PARAMETER = var.credentials_parameter_name
      ALERT_TOPIC_ARN       = var.alert_topic_arn
      PROJECT_NAME          = var.project_name
      LEGACY_START_SCHEDULE = var.legacy_start_schedule
      LEGACY_STOP_SCHEDULE  = var.legacy_stop_schedule
      UNLOCK_RELAY_ID       = var.unlock_relay_managed_id
      UNLOCK_DOCUMENT       = aws_ssm_document.unlock.name
      UNLOCK_RELAY_ROLE     = aws_iam_role.unlock_relay.name
      CONTROL_LOCK_TABLE    = aws_dynamodb_table.control_lock.name
    }
  }
  lifecycle {
    precondition {
      condition = !var.enabled || (
        can(regex("^[0-9]+$", var.ncp_app_instance_id)) &&
        can(regex("^[0-9]+$", var.ncp_db_instance_id)) &&
        var.ncp_app_instance_id != var.ncp_db_instance_id &&
        can(regex("^mi-[0-9a-f]{17}$", var.unlock_relay_managed_id)) &&
        can(cidrnetmask("${var.ncp_app_public_ip}/32")) &&
        can(regex("^https://[^/]+/", var.app_health_url))
      )
      error_message = "Enabling control requires distinct real NCP instance IDs, app IPv4 and an HTTPS health URL after host preparation/cutover."
    }
  }
  depends_on = [aws_cloudwatch_log_group.controller, aws_iam_role_policy.controller]
}

# This account cannot reserve even one Lambda execution (unreserved quota floor).
# A conditional lease serializes server control without changing account quotas.
resource "aws_dynamodb_table" "control_lock" {
  name         = "${local.name}-lock"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "lock_id"
  attribute {
    name = "lock_id"
    type = "S"
  }
  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }
  server_side_encryption {
    enabled = true
  }
}

resource "aws_lambda_function_event_invoke_config" "controller" {
  function_name                = aws_lambda_function.controller.function_name
  maximum_event_age_in_seconds = 300
  maximum_retry_attempts       = 1
}

resource "aws_scheduler_schedule_group" "ncp" {
  name = "${var.project_name}-ncp"
}

resource "aws_sqs_queue" "delivery_failures" {
  name                      = "${local.name}-delivery-failures"
  message_retention_seconds = 259200
  sqs_managed_sse_enabled   = true
}

resource "aws_scheduler_schedule" "daily" {
  depends_on = [aws_iam_role_policy.invoke, aws_lambda_function_event_invoke_config.controller]
  for_each = {
    start = "cron(0 12 * * ? *)"
    stop  = "cron(0 3 * * ? *)"
  }
  name                         = "${var.project_name}-ncp-${each.key}-env"
  group_name                   = aws_scheduler_schedule_group.ncp.name
  schedule_expression          = each.value
  schedule_expression_timezone = "Asia/Seoul"
  state                        = var.enabled ? "ENABLED" : "DISABLED"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_lambda_function.controller.arn
    role_arn = aws_iam_role.invoke.arn
    # Scheduler substitutes the literal token before JSON decoding. jsonencode
    # escapes < and > to Unicode sequences and prevents that substitution.
    input = <<-JSON
      {"action":"${each.key}","scheduled_time":"<aws.scheduler.scheduled-time>"}
    JSON
    retry_policy {
      maximum_event_age_in_seconds = 300
      maximum_retry_attempts       = 2
    }
    dead_letter_config {
      arn = aws_sqs_queue.delivery_failures.arn
    }
  }
}

variable "legacy_keep_stopped_start" {
  description = "UTC time after DNS cache drain; stop-only AWS cold standby begins then. Disable this root before AWS return."
  type        = string
  default     = null
}

# Original AWS start/stop schedules remain disabled. This NCP-owned, stop-only
# schedule preserves the old machines while stopping RDS after its 7-day auto-start.
resource "aws_scheduler_schedule" "legacy_keep_stopped" {
  name                         = "${var.project_name}-aws-cold-standby"
  group_name                   = aws_scheduler_schedule_group.ncp.name
  schedule_expression          = "rate(1 hour)"
  schedule_expression_timezone = "UTC"
  start_date                   = var.legacy_keep_stopped_start
  state                        = var.enabled ? "ENABLED" : "DISABLED"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = "arn:aws:lambda:${var.aws_region}:${var.aws_account_id}:function:${var.project_name}-stop-env"
    role_arn = "arn:aws:iam::${var.aws_account_id}:role/${var.project_name}-eventbridge-scheduler"
    input    = jsonencode({ reason = "NCP active; preserve original AWS cold standby" })
    retry_policy {
      maximum_event_age_in_seconds = 300
      maximum_retry_attempts       = 2
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "lambda_errors" {
  alarm_name          = "${local.name}-errors"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  dimensions          = { FunctionName = aws_lambda_function.controller.function_name }
  alarm_actions       = [var.alert_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "delivery_failures" {
  alarm_name          = "${local.name}-delivery-failures"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  dimensions          = { QueueName = aws_sqs_queue.delivery_failures.name }
  alarm_actions       = [var.alert_topic_arn]
}

output "operation" {
  value = {
    enabled                         = var.enabled
    timezone                        = "Asia/Seoul"
    start                           = "12:00"
    stop                            = "03:00 next day"
    lambda_name                     = aws_lambda_function.controller.function_name
    credential_parameter            = var.credentials_parameter_name
    original_aws_schedules_modified = false
  }
}
