import base64
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import importlib.util
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
import urllib.error

spec = importlib.util.spec_from_file_location("ncp_handler", Path(__file__).parents[1] / "lambda/handler.py")
module = importlib.util.module_from_spec(spec)
import sys
sys.modules[spec.name] = module
spec.loader.exec_module(module)


def server(instance, role, state="NSTOP", operation="NULL"):
    return {"serverInstanceNo": instance, "serverName": "afternote-" + role, "regionCode": "KR",
            "serverSpecCode": "c2-g3a", "publicIp": "203.0.113.10" if role == "app" else "",
            "serverInstanceStatus": {"code": state}, "serverInstanceOperation": {"code": operation}}


class Clock:
    value = 0
    def __call__(self):
        return self.value
    def sleep(self, seconds):
        self.value += seconds


class Client:
    def __init__(self, state="NSTOP"):
        self.servers = {"111": server("111", "app", state), "222": server("222", "db", state)}
        self.changes = []
        self.stuck_app = False
    def detail(self, instance):
        return copy.deepcopy(self.servers[instance])
    def change(self, instance, target):
        self.changes.append((instance, target))
        if not (self.stuck_app and instance == "111"):
            self.servers[instance]["serverInstanceStatus"]["code"] = target


class ControlTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 13, 3, 0, tzinfo=timezone.utc)  # 12:00 KST
        self.settings = module.Settings("111", "222", "203.0.113.10", "https://afternote.kro.kr/actuator/health", "/afternote/ncp/scheduler/credentials", "arn:aws:sns:ap-northeast-2:079477842373:afternote-scheduler-alerts")
        self.settings = module.Settings(**{**self.settings.__dict__, 'relay_id': 'mi-0123456789abcdef0'})
        self.ssm, self.scheduler, self.sns = Mock(), Mock(), Mock()
        self.ssm.describe_instance_information.return_value = {'InstanceInformationList': [{'IPAddress': '10.60.1.10', 'IamRole': self.settings.relay_role, 'PingStatus': 'Online'}]}
        self.ssm.send_command.return_value = {'Command': {'CommandId': 'test-command'}}
        self.ssm.get_command_invocation.return_value = {'Status': 'Success'}
        self.scheduler.get_schedule.return_value = {"State": "DISABLED"}
        self.ssm.get_parameter.return_value = {"Parameter": {"Value": json.dumps({"access_key": "test-access", "secret_key": "test-secret"})}}
        self.context = Mock()
        self.context.get_remaining_time_in_millis.return_value = 840000
        self.client, self.clock = Client(), Clock()
        self.check_health = Mock(return_value=True)

    def execute(self, action="start", scheduled=None):
        return module.control({"action": action, "scheduled_time": (scheduled or self.now).isoformat()}, self.context,
                              self.settings, self.ssm, self.scheduler, self.sns, now=self.now,
                              clock=self.clock, sleep=self.clock.sleep, factory=lambda _: self.client,
                              check_health=self.check_health)

    def test_starts_app_relay_then_db_unlocks_and_checks_health(self):
        self.assertEqual(self.execute()["order"], ["app", "db"])
        self.assertEqual(self.client.changes, [("111", "RUN"), ("222", "RUN")])
        self.check_health.assert_called_once()
        self.ssm.get_parameter.assert_called_once_with(Name=self.settings.parameter, WithDecryption=True)

    def test_unlock_failure_blocks_health_and_alerts(self):
        self.ssm.get_command_invocation.return_value = {'Status': 'Failed', 'StandardErrorContent': 'secret-value'}
        with self.assertRaises(module.ControlError) as error: self.execute()
        self.check_health.assert_not_called()
        self.assertNotIn('secret-value', str(error.exception))
        self.sns.publish.assert_called_once()

    def test_wrong_relay_identity_never_sends_command(self):
        self.ssm.describe_instance_information.return_value = {'InstanceInformationList': [{'IPAddress': '10.60.1.99', 'IamRole': self.settings.relay_role, 'PingStatus': 'Online'}]}
        with self.assertRaises(module.ControlError): self.execute()
        self.ssm.send_command.assert_not_called()

    def test_offline_relay_times_out_without_command(self):
        self.ssm.describe_instance_information.return_value = {'InstanceInformationList': []}
        with self.assertRaises(module.ControlError): self.execute()
        self.ssm.send_command.assert_not_called()

    def test_command_contains_no_secrets_or_shell_parameters(self):
        self.execute()
        call = self.ssm.send_command.call_args.kwargs
        self.assertEqual(call['DocumentName'], self.settings.unlock_document)
        self.assertNotIn('Parameters', call)
        self.assertNotIn('test-secret', str(call))

    def test_stop_does_not_attempt_unlock(self):
        self.client = Client('RUN')
        self.execute('stop')
        self.ssm.send_command.assert_not_called()

    def test_stops_app_before_db(self):
        self.client = Client("RUN")
        self.assertEqual(self.execute("stop")["status"], "stopped")
        self.assertEqual(self.client.changes, [("111", "NSTOP"), ("222", "NSTOP")])
        self.scheduler.get_schedule.assert_not_called()

    def test_repeated_start_and_stop_are_idempotent(self):
        self.client = Client("RUN")
        self.execute()
        self.assertEqual(self.client.changes, [])
        self.client = Client("NSTOP")
        self.execute("stop")
        self.assertEqual(self.client.changes, [])

    def test_old_aws_schedule_blocks_ncp_start_before_reading_secrets(self):
        self.scheduler.get_schedule.return_value = {"State": "ENABLED"}
        with self.assertRaises(module.ControlError):
            self.execute()
        self.ssm.get_parameter.assert_not_called()
        self.assertEqual(self.client.changes, [])

    def test_retired_aws_schedules_do_not_block_ncp_start(self):
        class RetiredSchedule(Exception):
            response = {"Error": {"Code": "ResourceNotFoundException"}}
        self.scheduler.get_schedule.side_effect = RetiredSchedule()
        self.assertEqual(self.execute()["status"], "started")
        self.assertEqual(self.client.changes, [("111", "RUN"), ("222", "RUN")])

    def test_stale_event_does_not_wake_servers(self):
        with self.assertRaises(module.ControlError):
            self.execute(scheduled=self.now - timedelta(minutes=6))
        self.ssm.get_parameter.assert_not_called()

    def test_unsubstituted_scheduler_token_never_controls_servers(self):
        with self.assertRaisesRegex(module.ControlError, "concrete scheduled timestamp"):
            module.control({"action": "stop", "scheduled_time": "<aws.scheduler.scheduled-time>"},
                           self.context, self.settings, self.ssm, self.scheduler, self.sns, now=self.now)
        self.ssm.get_parameter.assert_not_called()
        self.assertEqual(self.client.changes, [])

    def test_future_event_is_rejected(self):
        with self.assertRaises(module.ControlError):
            self.execute(scheduled=self.now + timedelta(minutes=2))
        self.assertEqual(self.client.changes, [])

    def test_outside_operating_hours_is_rejected(self):
        self.now = self.now.replace(hour=1)  # 10:00 KST
        with self.assertRaises(module.ControlError):
            self.execute()
        self.assertEqual(self.client.changes, [])

    def test_wrong_instance_identity_never_changes_any_server(self):
        self.client.servers["111"]["serverName"] = "another-project"
        with self.assertRaises(module.ControlError):
            self.execute()
        self.assertEqual(self.client.changes, [])

    def test_public_db_is_rejected_on_start(self):
        self.client.servers["222"]["publicIp"] = "198.51.100.99"
        with self.assertRaises(module.ControlError):
            self.execute()
        self.assertEqual(self.client.changes, [])

    def test_failed_app_stop_does_not_stop_db_or_force_stop(self):
        self.client = Client("RUN")
        self.client.stuck_app = True
        with self.assertRaises(module.ControlError):
            self.execute("stop")
        self.assertEqual(self.client.changes, [("111", "NSTOP")])
        self.sns.publish.assert_called_once()

    def test_vm_run_is_not_enough_without_application_health(self):
        self.check_health.return_value = False
        with self.assertRaises(module.ControlError):
            self.execute()
        self.sns.publish.assert_called_once()

    def test_inflight_start_is_observed_without_duplicate_start(self):
        client = Mock()
        client.detail.side_effect = [server("111", "app", "NSTOP", "START"), server("111", "app", "RUN")]
        module.ensure(client, "111", "afternote-app", "RUN", 30, self.clock, self.clock.sleep)
        client.change.assert_not_called()

    def test_disabled_handler_cannot_read_aws_or_ncp(self):
        with patch.dict(os.environ, {"CONTROL_ENABLED": "false"}, clear=True):
            self.assertEqual(module.handler({}, None), {"status": "disabled"})

    def test_exception_does_not_expose_credentials(self):
        self.ssm.get_parameter.side_effect = RuntimeError("test-secret")
        with self.assertRaises(module.ControlError) as error:
            self.execute()
        self.assertNotIn("test-secret", str(error.exception))
        self.assertNotIn("test-secret", self.sns.publish.call_args.kwargs["Message"])


class LeaseTest(unittest.TestCase):
    def test_lease_exceeds_lambda_timeout_and_is_atomic(self):
        client=Mock()
        module.acquire_lock(client,'table','owner',epoch=lambda:1000)
        call=client.put_item.call_args.kwargs
        self.assertEqual(call['Item']['expires_at'],{'N':'1900'})
        self.assertIn('attribute_not_exists',call['ConditionExpression'])

    def test_failed_acquire_does_not_log_details(self):
        client=Mock();client.put_item.side_effect=RuntimeError('private')
        with self.assertRaises(module.ControlError) as error: module.acquire_lock(client,'table','owner')
        self.assertNotIn('private',str(error.exception))
        client.delete_item.assert_not_called()

    def test_release_checks_ownership(self):
        client=Mock();module.release_lock(client,'table','owner')
        call=client.delete_item.call_args.kwargs
        self.assertEqual(call['ExpressionAttributeValues'],{':owner':{'S':'owner'}})
        self.assertEqual(call['ConditionExpression'],'#owner = :owner')


class ApiTest(unittest.TestCase):
    def test_signature_and_standard_stop_parameters(self):
        opener = Mock(return_value=io.BytesIO(json.dumps({"stopServerInstancesResponse": {"returnCode": "0"}}).encode()))
        client = module.NcpClient({"access_key": "access", "secret_key": "secret"}, opener=opener, epoch=lambda: 123)
        client.change("111", "NSTOP")
        request = opener.call_args.args[0]
        path = request.full_url.removeprefix("https://ncloud.apigw.ntruss.com")
        expected = base64.b64encode(hmac.new(b"secret", f"GET {path}\n123000\naccess".encode(), hashlib.sha256).digest()).decode()
        self.assertEqual(request.get_header("X-ncp-apigw-signature-v2"), expected)
        self.assertIn("serverInstanceNoList.1=111", request.full_url)
        self.assertNotIn("force", request.full_url.lower())

    def test_only_supported_api_actions_are_exposed(self):
        opener = Mock()
        client = module.NcpClient({"access_key": "access", "secret_key": "secret"}, opener=opener)
        with self.assertRaises(module.ControlError):
            client.call("interruptServerInstance")
        opener.assert_not_called()

    def test_api_error_body_is_not_logged(self):
        opener = Mock(side_effect=urllib.error.HTTPError("https://ncloud.apigw.ntruss.com", 401, "Unauthorized", {}, io.BytesIO(b"secret")))
        client = module.NcpClient({"access_key": "access", "secret_key": "secret"}, opener=opener)
        with self.assertRaises(module.ControlError) as error:
            client.detail("111")
        self.assertNotIn("secret", str(error.exception))

    def test_tls_uses_selected_ncp_ip_and_original_domain_sni(self):
        context, sock = Mock(), Mock()
        with patch.object(module.ssl, "create_default_context", return_value=context), patch.object(module.socket, "create_connection", return_value=sock) as connect:
            connection = module.PinnedHTTPSConnection("afternote.kro.kr", "203.0.113.10")
            connection.connect()
            connect.assert_called_once_with(("203.0.113.10", 443), 5)
            context.wrap_socket.assert_called_once_with(sock, server_hostname="afternote.kro.kr")


if __name__ == "__main__":
    unittest.main()
