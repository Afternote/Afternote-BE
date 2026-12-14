variable "project_name" {
  type        = string
  description = "Short resource prefix."
  default     = "afternote"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,15}$", var.project_name))
    error_message = "Use 3-16 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "zone" {
  type        = string
  description = "Keep app, DB and optional maintenance NAT in one Korean zone. Confirm g3a availability in the account."
  default     = "KR-2"
  validation {
    condition     = contains(["KR-1", "KR-2"], var.zone)
    error_message = "Choose KR-1 or KR-2 after checking the account catalog."
  }
}

variable "server_image_number" {
  type        = string
  description = "Pinned NCP Ubuntu 24.04 KVM image number obtained from the read-only catalog. No guessed default."
  default     = "104630229"
  validation {
    condition     = can(regex("^[0-9]+$", var.server_image_number))
    error_message = "Use the numeric image number returned by NCP."
  }
}

variable "login_key_name" {
  type        = string
  description = "Optional existing NCP login key. Null plans a new Terraform-managed server login key."
  default     = null
  validation {
    condition     = var.login_key_name == null || try(length(trimspace(var.login_key_name)) > 0, false)
    error_message = "Specify an existing NCP login key. API Access Keys and server login keys are different."
  }
}

variable "ssh_public_key" {
  type        = string
  description = "OpenSSH public key for the deployment user. Never supply a private key."
  default     = null
  validation {
    condition     = var.ssh_public_key == null || can(regex("^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256) [A-Za-z0-9+/=]+( [^\\r\\n]*)?$", trimspace(var.ssh_public_key)))
    error_message = "Supply one OpenSSH public key line."
  }
}

variable "ssh_ingress_cidrs" {
  type        = set(string)
  description = "Explicit operator/deployment IPv4 ranges allowed to SSH to the app. No open-to-world SSH."
  validation {
    condition = length(var.ssh_ingress_cidrs) > 0 && alltrue([
      for cidr in var.ssh_ingress_cidrs : can(cidrnetmask(cidr)) && try(tonumber(split("/", cidr)[1]) >= 24, false)
    ])
    error_message = "Provide IPv4 CIDRs with prefix /24 or narrower; use your actual public IP/32."
  }
}

variable "deploy_user" {
  type        = string
  description = "Linux user initialized with the public SSH key."
  default     = "deploy"
  validation {
    condition     = can(regex("^[a-z][a-z0-9_-]{0,15}$", var.deploy_user)) && var.deploy_user != "root"
    error_message = "Use a non-root Linux username of up to 16 characters."
  }
}

variable "enable_maintenance_nat" {
  type        = bool
  description = "Temporary DB package-update egress. False removes NAT and its default route. Extra cost is excluded from the baseline."
  default     = false
}

variable "billing_days" {
  type        = number
  description = "Estimate only; never controls server lifecycle or implements daily scheduling."
  default     = 30
  validation {
    condition     = contains([28, 29, 30, 31], var.billing_days)
    error_message = "Use 28, 29, 30 or 31 days."
  }
}
