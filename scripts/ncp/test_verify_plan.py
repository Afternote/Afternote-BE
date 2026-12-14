#!/usr/bin/env python3
"""Reject changes that violate the reviewed migration budget or DB isolation."""
import copy
import json
from pathlib import Path
import unittest

from verify_plan import PlanError, verify


class PlanPolicyTest(unittest.TestCase):
    def setUp(self):
        self.plan = copy.deepcopy(json.loads((Path(__file__).parent / "fixtures/approved-plan.json").read_text()))

    def resource(self, address):
        return next(r for r in self.plan["planned_values"]["root_module"]["resources"] if r["address"] == address)

    def test_accept_actual_account_plan(self):
        result = verify(self.plan)
        self.assertEqual(result["managed_resources"], 17)
        self.assertEqual(result["estimated_krw_including_vat"], 105652.8)

    def test_reject_extra_disk_capacity(self):
        self.resource("ncloud_server.db")["values"]["base_block_storage_size"] = 50
        with self.assertRaises(PlanError):
            verify(self.plan)

    def test_reject_non_ascii_init_script_before_apply(self):
        self.resource("ncloud_init_script.ssh")["values"]["content"] = "#!/bin/bash\n# 설명\ntrue\n"
        with self.assertRaises(PlanError):
            verify(self.plan)

    def test_reject_data_disk_without_protection(self):
        self.resource("ncloud_block_storage.db_data")["values"]["return_protection"] = False
        with self.assertRaises(PlanError): verify(self.plan)

    def test_reject_wrong_data_disk_size(self):
        self.resource("ncloud_block_storage.db_data")["values"]["size"] = 30
        with self.assertRaises(PlanError): verify(self.plan)

    def test_reject_hdd_in_place_of_cb1(self):
        self.resource("ncloud_server.db")["values"]["base_block_storage_volume_type"] = "FB1"
        with self.assertRaises(PlanError):
            verify(self.plan)

    def test_reject_monthly_compute_billing(self):
        self.resource("ncloud_server.app")["values"]["fee_system_type_code"] = "FXSUM"
        with self.assertRaises(PlanError):
            verify(self.plan)

    def test_reject_public_db(self):
        self.resource("ncloud_subnet.db")["values"]["subnet_type"] = "PUBLIC"
        with self.assertRaises(PlanError):
            verify(self.plan)

    def test_reject_db_public_cidr(self):
        self.resource("ncloud_access_control_group_rule.db")["values"]["inbound"][0]["ip_block"] = "0.0.0.0/0"
        with self.assertRaises(PlanError):
            verify(self.plan)

    def test_reject_public_ip_targeting_db(self):
        config = self.plan["configuration"]["root_module"]["resources"]
        public_ip = next(r for r in config if r["address"] == "ncloud_public_ip.app")
        public_ip["expressions"]["server_instance_no"]["references"] = ["ncloud_server.db.id"]
        with self.assertRaises(PlanError):
            verify(self.plan)

    def test_reject_additional_aws_resources(self):
        self.plan["planned_values"]["root_module"]["resources"].append({"address": "aws_s3_bucket.new", "mode": "managed", "type": "aws_s3_bucket", "values": {}})
        with self.assertRaises(PlanError):
            verify(self.plan)

    def test_reject_default_nat_cost(self):
        self.plan["planned_values"]["root_module"]["resources"].append({"address": "ncloud_nat_gateway.maintenance[0]", "mode": "managed", "type": "ncloud_nat_gateway", "values": {}})
        with self.assertRaises(PlanError):
            verify(self.plan)

    def test_reject_replacement(self):
        self.plan["resource_changes"][0]["change"]["actions"] = ["delete", "create"]
        with self.assertRaises(PlanError):
            verify(self.plan)

    def test_reject_wrong_catalog_memory(self):
        data = self.plan["prior_state"]["values"]["root_module"]["resources"]
        spec = next(r for r in data if r["address"] == "data.ncloud_server_specs.budget")
        spec["values"]["server_spec_list"][0]["memory_size"] = 2147483648
        with self.assertRaises(PlanError):
            verify(self.plan)

    def test_reject_claiming_scheduler_is_installed(self):
        self.plan["planned_values"]["outputs"]["daily_schedule_contract"]["value"]["scheduler_installed"] = True
        with self.assertRaises(PlanError):
            verify(self.plan)


if __name__ == "__main__":
    unittest.main()
