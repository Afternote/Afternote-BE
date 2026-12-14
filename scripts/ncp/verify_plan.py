#!/usr/bin/env python3
"""Check an exported Terraform plan against the approved two-server NCP budget.

Reads JSON only. Never invokes Terraform or cloud APIs and never applies a plan.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys


class PlanError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise PlanError(message)


def resources(module):
    found = list(module.get("resources", []))
    for child in module.get("child_modules", []):
        found.extend(resources(child))
    return found


def verify(plan, allow_maintenance=False):
    current = resources(plan["planned_values"]["root_module"])
    prior = resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {}))
    indexed = {r["address"]: r for r in prior + current}
    managed = {r["address"]: r for r in current if r["mode"] == "managed"}
    core = {
        "ncloud_vpc.main", "ncloud_subnet.app", "ncloud_subnet.db", "ncloud_route_table.db",
        "ncloud_route_table_association.db", "ncloud_network_interface.app", "ncloud_network_interface.db",
        "ncloud_access_control_group.app", "ncloud_access_control_group.db",
        "ncloud_access_control_group_rule.app", "ncloud_access_control_group_rule.db",
        "ncloud_init_script.ssh", "ncloud_server.app", "ncloud_server.db", "ncloud_public_ip.app", "ncloud_block_storage.db_data",
    }
    nat = {"ncloud_subnet.maintenance_nat[0]", "ncloud_nat_gateway.maintenance[0]", "ncloud_route.maintenance_egress[0]"}
    optional = {"ncloud_login_key.server[0]"} | (nat if allow_maintenance else set())
    require(core.issubset(managed), "Required NCP resources are missing")
    require(set(managed).issubset(core | optional), "Unexpected/cost-changing resources; AWS and unapproved storage resources must remain outside this root")
    for change in plan.get("resource_changes", []):
        if change["mode"] == "managed":
            require("delete" not in change["change"]["actions"], "Deletion/replacement is not approved by this creation review")

    values = lambda address: indexed[address]["values"]
    config = {r["address"]: r for r in plan["configuration"]["root_module"]["resources"]}
    def references(address, field, expected):
        return expected in config[address].get("expressions", {}).get(field, {}).get("references", [])

    script = values("ncloud_init_script.ssh").get("content", "")
    require(script.isascii() and script.startswith("#!/bin/bash\n"), "NCP init script must retain its shebang and contain ASCII only")

    for address in ("ncloud_server.app", "ncloud_server.db"):
        server = values(address)
        require(server["server_spec_code"] == "c2-g3a", "Server must be c2-g3a")
        require(server["base_block_storage_size"] == 30 and server["base_block_storage_volume_type"] == "CB1", "Each root disk must be exactly 30 GB CB1")
        require(server["fee_system_type_code"] == "MTRAT", "Hourly billing is required for daily shutdown savings")
        require(server["is_protect_server_termination"] is True, "Server return protection must remain enabled")
    disk = values("ncloud_block_storage.db_data")
    require(disk["size"] == 20 and disk["volume_type"] == "CB1" and disk["hypervisor_type"] == "KVM", "DB data disk must be 20GB CB1 KVM")
    require(disk["return_protection"] is True, "DB data disk return protection is required")
    require(references("ncloud_block_storage.db_data", "server_instance_no", "ncloud_server.db.id"), "Data disk must attach only to DB")
    require(values("ncloud_server.app")["zone"] == values("ncloud_server.db")["zone"], "App and DB must share a zone")
    require(values("ncloud_subnet.db")["subnet_type"] == "PRIVATE", "DB subnet must be PRIVATE")
    require(values("ncloud_subnet.app")["subnet_type"] == "PUBLIC", "App subnet must be PUBLIC")
    require(values("ncloud_route_table.db")["supported_subnet_type"] == "PRIVATE", "DB route table must be private")
    require(references("ncloud_server.db", "subnet_no", "ncloud_subnet.db.id"), "DB server is not attached to private subnet")
    require(references("ncloud_network_interface.db", "subnet_no", "ncloud_subnet.db.id"), "DB NIC is not attached to private subnet")
    require(references("ncloud_route_table_association.db", "route_table_no", "ncloud_route_table.db.id"), "DB private route association is missing")
    require(references("ncloud_public_ip.app", "server_instance_no", "ncloud_server.app.id"), "Public IP must only be assigned to app")
    inbound = values("ncloud_access_control_group_rule.db")["inbound"]
    require(len(inbound) == 2 and {r["port_range"] for r in inbound} == {"22", "3306"}, "DB may only expose SSH/MySQL to its ACG source")
    require(all(r["protocol"] == "TCP" and not r.get("ip_block") for r in inbound), "DB inbound must use ACG sources, not public CIDRs")
    for rule in values("ncloud_access_control_group_rule.app")["inbound"]:
        require(rule["port_range"] != "22" or rule.get("ip_block") != "0.0.0.0/0", "SSH must not be open to the world")
    if set(managed) & nat:
        require(allow_maintenance and nat.issubset(managed), "Maintenance NAT must be explicit and complete")
        require(values("ncloud_subnet.maintenance_nat[0]")["usage_type"] == "NATGW", "Maintenance NAT needs its own NATGW subnet")

    spec = values("data.ncloud_server_specs.budget")["server_spec_list"]
    require(len(spec) == 1 and spec[0]["cpu_count"] == 2 and spec[0]["memory_size"] == 4294967296 and spec[0]["hypervisor_type"] == "KVM", "Account catalog spec does not match 2 vCPU / 4 GiB KVM")
    image = values("data.ncloud_server_image_numbers.ubuntu")["image_number_list"]
    require(len(image) == 1 and image[0]["os_type"] == "UBUNTU" and image[0]["hypervisor_type"] == "KVM", "Expected Ubuntu KVM image")
    require(image[0]["cpu_architecture_type"] in {"X86_64", "AMD64"}, "Image must support linux/amd64 deployment")
    outputs = {name: plan["planned_values"]["outputs"][name]["value"]
               for name in ("monthly_estimate_krw", "storage_plan", "daily_schedule_contract")}
    estimate = outputs["monthly_estimate_krw"]
    days = estimate["days"]
    require(days in {28, 29, 30, 31}, "Invalid estimate month length")
    expected = (2 * 92 * 15 * days + 80 * 0.16 * 24 * days + 5.6 * 24 * days) * 1.1
    require(abs(estimate["total_including_vat"] - expected) < 0.01, "Monthly estimate differs from the approved rates and 15h assumption")
    require(outputs["storage_plan"]["total_gb"] == 80, "Disk total must remain 80 GB")
    require(outputs["storage_plan"].get("encryption_managed_by_terraform") is False, "LUKS is configured on the host, not by the cloud volume resource")
    schedule = outputs["daily_schedule_contract"]
    require(schedule["assumed_daily_run_hours"] == 15 and schedule["scheduler_installed"] is False, "Do not claim an uninstalled daily scheduler is active")
    require(schedule["start_order"] == ["app", "db", "unlock", "health"], "Start relay before encrypted DB unlock")
    return {"managed_resources": len(managed), "types": dict(Counter(r["type"] for r in managed.values())),
            "estimated_krw_including_vat": round(expected, 2), "days": days,
            "maintenance_nat_on": bool(set(managed) & nat), "actual_creation_performed": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan_json", type=Path)
    parser.add_argument("--allow-maintenance-nat", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(verify(json.loads(args.plan_json.read_text()), args.allow_maintenance_nat), indent=2))
    except (PlanError, KeyError, TypeError, OSError, ValueError) as error:
        print(str(error) if isinstance(error, PlanError) else "Invalid Terraform review JSON", file=sys.stderr)
        sys.exit(1)
