# Hybrid registration is a later, one-time CLI operation. Activation secrets and
# the LUKS key must never be Terraform resources/inputs/state.
variable "unlock_relay_managed_id" {
  type    = string
  default = ""
  validation {
    condition     = var.unlock_relay_managed_id == "" || can(regex("^mi-[0-9a-f]{17}$", var.unlock_relay_managed_id))
    error_message = "Use the SSM hybrid managed-node ID of the NCP app server."
  }
}

resource "aws_iam_role" "unlock_relay" {
  name = "${var.project_name}-ncp-unlock-relay"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow", Principal = { Service = "ssm.amazonaws.com" }, Action = "sts:AssumeRole"
      Condition = { StringEquals = { "aws:SourceAccount" = var.aws_account_id } }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "unlock_agent" {
  role       = aws_iam_role.unlock_relay.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "unlock_key" {
  role = aws_iam_role.unlock_relay.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow", Action = ["ssm:GetParameter"]
        Resource = "arn:aws:ssm:${var.aws_region}:${var.aws_account_id}:parameter/afternote/ncp/mysql/luks-key"
      },
      {
        # Core agent policy includes GetParameter(s) on *. Narrow its secret access.
        Effect      = "Deny", Action = ["ssm:GetParameter", "ssm:GetParameters"]
        NotResource = "arn:aws:ssm:${var.aws_region}:${var.aws_account_id}:parameter/afternote/ncp/mysql/luks-key"
      },
      { Effect = "Deny", Action = ["ssm:GetParametersByPath"], Resource = "*" }
    ]
  })
}

resource "aws_ssm_document" "unlock" {
  name            = "${var.project_name}-ncp-unlock-mysql"
  document_type   = "Command"
  document_format = "JSON"
  content = jsonencode({
    schemaVersion = "2.2"
    description   = "Fixed app relay; LUKS key is fetched on host, never passed as a command parameter"
    mainSteps = [{
      action = "aws:runShellScript", name = "unlockMysql"
      inputs = { timeoutSeconds = "240", runCommand = ["/usr/bin/python3 /usr/local/sbin/afternote-unlock-relay"] }
    }]
  })
}

output "unlock_setup" {
  value = {
    activation_iam_role               = aws_iam_role.unlock_relay.name
    managed_node_id                   = var.unlock_relay_managed_id
    document                          = aws_ssm_document.unlock.name
    key_parameter                     = "/afternote/ncp/mysql/luks-key"
    registration_managed_by_terraform = false
  }
}
