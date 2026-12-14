resource "ncloud_vpc" "main" {
  name            = "${var.project_name}-vpc"
  ipv4_cidr_block = local.vpc_cidr
}

resource "ncloud_subnet" "app" {
  name           = "${var.project_name}-app-public"
  vpc_no         = ncloud_vpc.main.id
  subnet         = local.app_cidr
  zone           = var.zone
  network_acl_no = ncloud_vpc.main.default_network_acl_no
  subnet_type    = "PUBLIC"
  usage_type     = "GEN"
}

resource "ncloud_subnet" "db" {
  name           = "${var.project_name}-db-private"
  vpc_no         = ncloud_vpc.main.id
  subnet         = local.db_cidr
  zone           = var.zone
  network_acl_no = ncloud_vpc.main.default_network_acl_no
  subnet_type    = "PRIVATE"
  usage_type     = "GEN"
}

resource "ncloud_route_table" "db" {
  name                  = "${var.project_name}-db-private"
  vpc_no                = ncloud_vpc.main.id
  supported_subnet_type = "PRIVATE"
}

resource "ncloud_route_table_association" "db" {
  subnet_no      = ncloud_subnet.db.id
  route_table_no = ncloud_route_table.db.id
}

resource "ncloud_network_interface" "app" {
  name                  = "${var.project_name}-app-nic"
  subnet_no             = ncloud_subnet.app.id
  private_ip            = local.app_private_ip
  access_control_groups = [ncloud_access_control_group.app.id]
}

resource "ncloud_network_interface" "db" {
  name                  = "${var.project_name}-db-nic"
  subnet_no             = ncloud_subnet.db.id
  private_ip            = local.db_private_ip
  access_control_groups = [ncloud_access_control_group.db.id]
}

# No NAT, additional public IP, or DB default Internet route in the normal plan.
resource "ncloud_subnet" "maintenance_nat" {
  count          = var.enable_maintenance_nat ? 1 : 0
  name           = "${var.project_name}-nat-public"
  vpc_no         = ncloud_vpc.main.id
  subnet         = local.nat_cidr
  zone           = var.zone
  network_acl_no = ncloud_vpc.main.default_network_acl_no
  subnet_type    = "PUBLIC"
  usage_type     = "NATGW"
}

resource "ncloud_nat_gateway" "maintenance" {
  count     = var.enable_maintenance_nat ? 1 : 0
  name      = "${var.project_name}-maintenance"
  vpc_no    = ncloud_vpc.main.id
  subnet_no = ncloud_subnet.maintenance_nat[0].id
  zone      = var.zone
}

resource "ncloud_route" "maintenance_egress" {
  count                  = var.enable_maintenance_nat ? 1 : 0
  route_table_no         = ncloud_route_table.db.id
  destination_cidr_block = "0.0.0.0/0"
  target_type            = "NATGW"
  target_no              = ncloud_nat_gateway.maintenance[0].id
  target_name            = ncloud_nat_gateway.maintenance[0].name
}
