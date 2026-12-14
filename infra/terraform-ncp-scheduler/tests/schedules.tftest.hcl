mock_provider "aws" {
  override_during = plan
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::079477842373:role/mock-ncp-control" }
  }
  mock_resource "aws_lambda_function" {
    defaults = { arn = "arn:aws:lambda:ap-northeast-2:079477842373:function:afternote-ncp-env" }
  }
  mock_resource "aws_scheduler_schedule_group" {
    defaults = { arn = "arn:aws:scheduler:ap-northeast-2:079477842373:schedule-group/afternote-ncp" }
  }
  mock_resource "aws_sqs_queue" {
    defaults = { arn = "arn:aws:sqs:ap-northeast-2:079477842373:afternote-ncp-env-delivery-failures" }
  }
}
mock_provider "archive" {
  override_during = plan
}

run "disabled_by_default" {
  command = plan
  assert {
    condition = alltrue([for action in ["start", "stop"] :
      strcontains(aws_scheduler_schedule.daily[action].target[0].input, "<aws.scheduler.scheduled-time>") &&
      !strcontains(aws_scheduler_schedule.daily[action].target[0].input, "\\u003c") &&
      jsondecode(aws_scheduler_schedule.daily[action].target[0].input).action == action
    ])
    error_message = "Scheduler context tokens must remain literal in the wire JSON; Unicode escaping prevents timestamp substitution."
  }
  assert {
    condition = (
      aws_scheduler_schedule.daily["start"].state == "DISABLED" &&
      aws_scheduler_schedule.daily["stop"].state == "DISABLED" &&
      aws_scheduler_schedule.legacy_keep_stopped.state == "DISABLED" &&
      aws_lambda_function.controller.environment[0].variables.CONTROL_ENABLED == "false"
    )
    error_message = "Preparing scheduler infrastructure must not activate cloud control."
  }
  assert {
    condition = (
      aws_scheduler_schedule.daily["start"].schedule_expression == "cron(0 12 * * ? *)" &&
      aws_scheduler_schedule.daily["stop"].schedule_expression == "cron(0 3 * * ? *)" &&
      aws_scheduler_schedule.daily["start"].schedule_expression_timezone == "Asia/Seoul" &&
      aws_scheduler_schedule.daily["stop"].schedule_expression_timezone == "Asia/Seoul"
    )
    error_message = "Operate 12:00 to 03:00 KST using 15-hour daily requests."
  }
  assert {
    condition = (
      aws_dynamodb_table.control_lock.billing_mode == "PAY_PER_REQUEST" &&
      aws_lambda_function.controller.environment[0].variables.CONTROL_LOCK_TABLE == "afternote-ncp-env-lock" &&
      aws_lambda_function_event_invoke_config.controller.maximum_event_age_in_seconds == 300 &&
      aws_scheduler_schedule.daily["start"].target[0].retry_policy[0].maximum_event_age_in_seconds == 300
    )
    error_message = "Serialize control and reject delayed start events."
  }
  assert {
    condition = (
      aws_lambda_function.controller.environment[0].variables.CREDENTIALS_PARAMETER == "/afternote/ncp/scheduler/credentials" &&
      !contains(keys(aws_lambda_function.controller.environment[0].variables), "NCLOUD_SECRET_KEY")
    )
    error_message = "Only the SSM name, never actual NCP keys, belongs in Terraform/Lambda environment."
  }
}

run "cannot_enable_before_server_ids_exist" {
  command = plan
  variables { enabled = true }
  expect_failures = [aws_lambda_function.controller]
}

run "prepared_cutover_configuration" {
  command = plan
  variables {
    enabled                 = true
    ncp_app_instance_id     = "111"
    ncp_db_instance_id      = "222"
    ncp_app_public_ip       = "203.0.113.10"
    unlock_relay_managed_id = "mi-0123456789abcdef0"
  }
  assert {
    condition     = aws_scheduler_schedule.daily["start"].state == "ENABLED" && aws_lambda_function.controller.environment[0].variables.CONTROL_ENABLED == "true"
    error_message = "An explicit enabled input activates both schedule and runtime gates."
  }
}

run "cannot_enable_without_encryption_relay" {
  command = plan
  variables {
    enabled             = true
    ncp_app_instance_id = "111"
    ncp_db_instance_id  = "222"
    ncp_app_public_ip   = "203.0.113.10"
  }
  expect_failures = [aws_lambda_function.controller]
}
