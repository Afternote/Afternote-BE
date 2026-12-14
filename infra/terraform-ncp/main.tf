locals {
  server_spec_code = "c2-g3a"
  root_disk_gb     = 30
  db_data_disk_gb  = 20
  volume_type      = "CB1"
  vpc_cidr         = "10.60.0.0/16"
  app_cidr         = "10.60.1.0/24"
  db_cidr          = "10.60.2.0/24"
  nat_cidr         = "10.60.3.0/24"
  app_private_ip   = "10.60.1.10"
  db_private_ip    = "10.60.2.10"
  ssh_public_key   = var.ssh_public_key != null ? trimspace(var.ssh_public_key) : trimspace(file("${path.module}/../terraform-pm/deploy-key.pub"))
  login_key_name   = var.login_key_name != null ? var.login_key_name : ncloud_login_key.server[0].key_name
  # Keep Korean annotations in the local template, but NCP accepts ASCII only.
  ssh_init_documented = templatefile("${path.module}/templates/ssh-init.sh.tftpl", {
    deploy_user       = var.deploy_user
    public_key_base64 = base64encode(local.ssh_public_key)
  })
  ssh_init_content = join("\n", [
    for line in split("\n", local.ssh_init_documented) : line
    if !startswith(trimspace(line), "#") || startswith(line, "#!")
  ])
}

resource "ncloud_login_key" "server" {
  count    = var.login_key_name == null ? 1 : 0
  key_name = "${var.project_name}-ncp-login"
}

resource "ncloud_init_script" "ssh" {
  name    = "${var.project_name}-ssh-init"
  os_type = "LNX"
  content = local.ssh_init_content
  lifecycle {
    precondition {
      condition     = can(regex("^[\\x00-\\x7F]*$", local.ssh_init_content))
      error_message = "NCP initScriptContent supports ASCII only; keep non-ASCII explanations in local comments."
    }
  }
}

resource "ncloud_server" "app" {
  name                           = "${var.project_name}-app"
  zone                           = var.zone
  subnet_no                      = ncloud_subnet.app.id
  server_image_number            = data.ncloud_server_image_numbers.ubuntu.image_number_list[0].server_image_number
  server_spec_code               = data.ncloud_server_specs.budget.server_spec_list[0].server_spec_code
  login_key_name                 = local.login_key_name
  init_script_no                 = ncloud_init_script.ssh.id
  fee_system_type_code           = "MTRAT"
  base_block_storage_size        = local.root_disk_gb
  base_block_storage_volume_type = local.volume_type
  is_protect_server_termination  = true
  network_interface {
    network_interface_no = ncloud_network_interface.app.id
    order                = 0
  }
  lifecycle {
    prevent_destroy = true
  }
  depends_on = [ncloud_access_control_group_rule.app]
}

resource "ncloud_server" "db" {
  name                           = "${var.project_name}-db"
  zone                           = var.zone
  subnet_no                      = ncloud_subnet.db.id
  server_image_number            = data.ncloud_server_image_numbers.ubuntu.image_number_list[0].server_image_number
  server_spec_code               = data.ncloud_server_specs.budget.server_spec_list[0].server_spec_code
  login_key_name                 = local.login_key_name
  init_script_no                 = ncloud_init_script.ssh.id
  fee_system_type_code           = "MTRAT"
  base_block_storage_size        = local.root_disk_gb
  base_block_storage_volume_type = local.volume_type
  is_protect_server_termination  = true
  network_interface {
    network_interface_no = ncloud_network_interface.db.id
    order                = 0
  }
  lifecycle {
    prevent_destroy = true
  }
  depends_on = [ncloud_access_control_group_rule.db]
}

resource "ncloud_public_ip" "app" {
  server_instance_no = ncloud_server.app.id
  description        = "AfterNote app only; DB must have no public IP"
}

# NCP-native encryption is unavailable on KVM. LUKS is configured after creation;
# creating this volume alone does NOT encrypt it or move MySQL data.
resource "ncloud_block_storage" "db_data" {
  name               = "${var.project_name}-db-data"
  server_instance_no = ncloud_server.db.id
  size               = local.db_data_disk_gb
  hypervisor_type    = "KVM"
  volume_type        = "CB1"
  zone               = var.zone
  return_protection  = true
  lifecycle {
    prevent_destroy = true
  }
}
