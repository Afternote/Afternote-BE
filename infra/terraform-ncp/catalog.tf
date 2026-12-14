data "ncloud_server_specs" "budget" {
  filter {
    name   = "server_spec_code"
    values = [local.server_spec_code]
  }

  lifecycle {
    postcondition {
      condition = (
        length(self.server_spec_list) == 1 &&
        try(self.server_spec_list[0].cpu_count, 0) == 2 &&
        try(self.server_spec_list[0].memory_size, 0) == 4 * 1024 * 1024 * 1024 &&
        try(self.server_spec_list[0].hypervisor_type, "") == "KVM" &&
        try(self.server_spec_list[0].generation_code, "") == "G3"
      )
      error_message = "The account catalog must return exactly c2-g3a / 2 vCPU / 4 GiB / KVM / G3. No automatic substitution."
    }
  }
}

data "ncloud_server_image_numbers" "ubuntu" {
  server_image_name = "ubuntu-24.04-base"
  hypervisor_type   = "KVM"
  filter {
    name   = "server_image_number"
    values = [var.server_image_number]
  }

  lifecycle {
    postcondition {
      condition = (
        length(self.image_number_list) == 1 &&
        try(self.image_number_list[0].hypervisor_type, "") == "KVM" &&
        try(self.image_number_list[0].os_type, "") == "UBUNTU" &&
        try(self.image_number_list[0].os_category_type, "") == "LINUX" &&
        contains(["X86_64", "AMD64"], upper(try(self.image_number_list[0].cpu_architecture_type, "")))
      )
      error_message = "Select the pinned Ubuntu 24.04 Linux KVM x86_64 image; image IDs must be checked against this account."
    }
    postcondition {
      condition = alltrue([
        for disk in try(self.image_number_list[0].block_storage_mapping_list, []) :
        disk.block_storage_size <= local.root_disk_gb * 1024 * 1024 * 1024
      ])
      error_message = "The image contains a disk larger than the 30 GB budget; review its disk mappings."
    }
  }
}

data "ncloud_login_key" "existing" {
  count = var.login_key_name != null ? 1 : 0
  filter {
    name   = "key_name"
    values = [var.login_key_name]
  }
  lifecycle {
    postcondition {
      condition     = length(self.login_key_list) == 1
      error_message = "The named NCP server login key must already exist in this account."
    }
  }
}
