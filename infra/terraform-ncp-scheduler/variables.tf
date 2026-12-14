variable "enabled" {
  type        = bool
  default     = false
  description = "Keeps both EventBridge schedules AND manual Lambda control disabled until cutover."
}
variable "project_name" {
  type    = string
  default = "afternote"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,15}$", var.project_name))
    error_message = "Use the same resource prefix as the NCP server root."
  }
}
variable "aws_region" {
  type    = string
  default = "ap-northeast-2"
}
variable "aws_account_id" {
  type    = string
  default = "079477842373"
}
variable "ncp_app_instance_id" {
  type    = string
  default = ""
}
variable "ncp_db_instance_id" {
  type    = string
  default = ""
}
variable "ncp_app_public_ip" {
  type    = string
  default = ""
}
variable "app_health_url" {
  type    = string
  default = "https://afternote.kro.kr/actuator/health"
}
variable "credentials_parameter_name" {
  type        = string
  default     = "/afternote/ncp/scheduler/credentials"
  description = "Existing SSM SecureString JSON with access_key/secret_key. Value is not managed by Terraform."
  validation {
    condition     = can(regex("^/[a-zA-Z0-9_./-]+$", var.credentials_parameter_name))
    error_message = "Use an absolute SSM Parameter Store name."
  }
}
variable "credentials_kms_key_arn" {
  type        = string
  default     = null
  description = "Optional customer-managed key for the existing SecureString; default uses AWS-managed SSM encryption."
}
variable "alert_topic_arn" {
  type        = string
  default     = "arn:aws:sns:ap-northeast-2:079477842373:afternote-scheduler-alerts"
  description = "Reuse the existing confirmed operations notification topic."
}
variable "legacy_start_schedule" {
  type    = string
  default = "afternote-start-env"
}
variable "legacy_stop_schedule" {
  type    = string
  default = "afternote-stop-env"
}
