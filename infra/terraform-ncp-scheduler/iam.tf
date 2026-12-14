resource "aws_iam_role" "controller" {
  name = "${local.name}-lambda"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "controller" {
  role = aws_iam_role.controller.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Effect   = "Allow", Action = ["ssm:GetParameter"]
        Resource = "arn:aws:ssm:${var.aws_region}:${var.aws_account_id}:parameter${var.credentials_parameter_name}"
      },
      {
        Effect = "Allow", Action = ["scheduler:GetSchedule"]
        Resource = [for name in [var.legacy_start_schedule, var.legacy_stop_schedule] :
        "arn:aws:scheduler:${var.aws_region}:${var.aws_account_id}:schedule/default/${name}"]
      },
      {
        Effect   = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aws/lambda/${local.name}:*"
      },
      { Effect = "Allow", Action = ["sns:Publish"], Resource = var.alert_topic_arn },
      {
        Effect = "Allow", Action = ["ssm:SendCommand"]
        Resource = concat([aws_ssm_document.unlock.arn], var.unlock_relay_managed_id == "" ? [] : [
          "arn:aws:ssm:${var.aws_region}:${var.aws_account_id}:managed-instance/${var.unlock_relay_managed_id}"
        ])
      },
      { Effect = "Allow", Action = ["ssm:DescribeInstanceInformation", "ssm:GetCommandInvocation"], Resource = "*" },
      {
        Effect   = "Allow", Action = ["dynamodb:PutItem", "dynamodb:DeleteItem"]
        Resource = aws_dynamodb_table.control_lock.arn
      }
      ], var.credentials_kms_key_arn == null ? [] : [
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = var.credentials_kms_key_arn }
    ])
  })
}

resource "aws_iam_role" "invoke" {
  name = "${local.name}-eventbridge"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "scheduler.amazonaws.com" }
      Condition = {
        StringEquals = { "aws:SourceAccount" = var.aws_account_id }
        ArnEquals    = { "aws:SourceArn" = aws_scheduler_schedule_group.ncp.arn }
      }
    }]
  })
}

resource "aws_iam_role_policy" "invoke" {
  role = aws_iam_role.invoke.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["lambda:InvokeFunction"], Resource = aws_lambda_function.controller.arn },
      { Effect = "Allow", Action = ["sqs:SendMessage"], Resource = aws_sqs_queue.delivery_failures.arn }
    ]
  })
}
