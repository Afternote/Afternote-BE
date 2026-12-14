terraform {
  required_version = ">= 1.10.0, < 2.0.0"

  required_providers {
    ncloud = {
      source  = "NaverCloudPlatform/ncloud"
      version = "= 4.0.7"
    }
  }

  # Partial configuration: see backend.hcl.example. Never reuse the AWS prod key.
  backend "s3" {}
}
