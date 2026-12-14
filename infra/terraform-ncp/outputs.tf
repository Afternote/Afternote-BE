output "app_public_ip" {
  value = ncloud_public_ip.app.public_ip
}

output "db_private_ip" {
  value = ncloud_network_interface.db.private_ip
}

output "deployment" {
  value = {
    environment        = "ncp-production"
    deploy_user        = var.deploy_user
    expected_db_host   = ncloud_network_interface.db.private_ip
    mysql_port         = 3306
    aws_s3_unchanged   = true
    app_server_id      = ncloud_server.app.id
    db_server_id       = ncloud_server.db.id
    maintenance_nat_on = var.enable_maintenance_nat
  }
}

output "daily_schedule_contract" {
  description = "Inputs for the subsequent EventBridge/Lambda integration. This output does not schedule or stop servers."
  value = {
    timezone                = "Asia/Seoul"
    start                   = "cron(0 12 * * ? *)"
    stop                    = "cron(0 3 * * ? *)"
    assumed_daily_run_hours = 15
    scheduler_installed     = false
    scheduler_prepared      = true
    scheduler_root          = "infra/terraform-ncp-scheduler"
    start_order             = ["app", "db", "unlock", "health"]
    stop_order              = ["app", "db"]
  }
}

output "storage_plan" {
  value = {
    app_root_gb                     = local.root_disk_gb
    db_root_gb                      = local.root_disk_gb
    db_data_gb                      = local.db_data_disk_gb
    total_gb                        = 2 * local.root_disk_gb + local.db_data_disk_gb
    volume_type                     = local.volume_type
    separate_db_disk                = true
    encryption_method               = "LUKS2: post-creation host setup required; root disks remain unencrypted"
    encryption_managed_by_terraform = false
    retained_when_off               = true
  }
}

output "db_data_volume_id" {
  value = ncloud_block_storage.db_data.id
}

output "monthly_estimate_krw" {
  description = "30-day reference rates; 15h/day must be implemented separately. Excludes AWS, backup, traffic and maintenance NAT."
  value = {
    days                     = var.billing_days
    compute_ex_vat           = 2 * 92 * 15 * var.billing_days
    storage_ex_vat           = (2 * local.root_disk_gb + local.db_data_disk_gb) * 0.16 * 24 * var.billing_days
    public_ip_ex_vat         = 5.6 * 24 * var.billing_days
    total_including_vat      = (2 * 92 * 15 * var.billing_days + (2 * local.root_disk_gb + local.db_data_disk_gb) * 0.16 * 24 * var.billing_days + 5.6 * 24 * var.billing_days) * 1.1
    maintenance_nat_included = false
  }
}
