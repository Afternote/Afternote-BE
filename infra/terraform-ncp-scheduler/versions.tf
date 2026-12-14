terraform {
  required_version = ">= 1.10.0, < 2.0.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 5.100.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "= 2.8.0"
    }
  }
  backend "s3" {}
}

provider "aws" {
  region              = var.aws_region
  profile             = "afternote-pm"
  allowed_account_ids = [var.aws_account_id]
}
