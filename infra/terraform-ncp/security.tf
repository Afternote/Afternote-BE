resource "ncloud_access_control_group" "app" {
  name   = "${var.project_name}-app"
  vpc_no = ncloud_vpc.main.id
}

resource "ncloud_access_control_group" "db" {
  name   = "${var.project_name}-db"
  vpc_no = ncloud_vpc.main.id
}

resource "ncloud_access_control_group_rule" "app" {
  access_control_group_no = ncloud_access_control_group.app.id
  inbound {
    protocol   = "TCP"
    ip_block   = "0.0.0.0/0"
    port_range = "80"
  }
  inbound {
    protocol   = "TCP"
    ip_block   = "0.0.0.0/0"
    port_range = "443"
  }
  dynamic "inbound" {
    for_each = var.ssh_ingress_cidrs
    content {
      protocol   = "TCP"
      ip_block   = inbound.value
      port_range = "22"
    }
  }
  outbound {
    protocol   = "TCP"
    ip_block   = "0.0.0.0/0"
    port_range = "1-65535"
  }
  dynamic "outbound" {
    for_each = toset(["53", "123"])
    content {
      protocol   = "UDP"
      ip_block   = "0.0.0.0/0"
      port_range = outbound.value
    }
  }
}

resource "ncloud_access_control_group_rule" "db" {
  access_control_group_no = ncloud_access_control_group.db.id
  dynamic "inbound" {
    for_each = toset(["22", "3306"])
    content {
      protocol                       = "TCP"
      source_access_control_group_no = ncloud_access_control_group.app.id
      port_range                     = inbound.value
    }
  }
  dynamic "outbound" {
    for_each = toset(["53", "80", "443"])
    content {
      protocol   = "TCP"
      ip_block   = "0.0.0.0/0"
      port_range = outbound.value
    }
  }
  dynamic "outbound" {
    for_each = toset(["53", "123"])
    content {
      protocol   = "UDP"
      ip_block   = "0.0.0.0/0"
      port_range = outbound.value
    }
  }
}
