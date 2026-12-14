#!/usr/bin/env python3
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("mysql_readiness", ROOT / "deploy/scripts/wait-for-mysql.py")
readiness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(readiness)


class Clock:
    value = 0
    def __call__(self):
        return self.value
    def sleep(self, seconds):
        self.value += seconds


class ReadinessTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.role = self.root / "role"
        self.role.write_text("app\n")
        self.env = self.root / ".env"
        self.env.write_text("DB_URL=jdbc:mysql://10.60.2.10:3306/afternote?serverTimezone=Asia/Seoul\nDB_USERNAME=afternote\nDB_PASSWORD='private$test-password'\n")
        self.image = "mysql@sha256:" + "a" * 64
        (self.root / ".mysql-client-image").write_text(self.image)
        self.clock = Clock()
        self.run = Mock(return_value=Mock(returncode=0))

    def execute(self, timeout=10):
        return readiness.wait(self.env, timeout, self.role, self.run, self.clock.sleep, self.clock)

    def test_checks_authenticated_tls_query_without_exposing_password_in_arguments(self):
        self.execute()
        args = self.run.call_args.args[0]
        self.assertIn("--ssl-mode=REQUIRED", args)
        self.assertIn("--database=afternote", args)
        self.assertIn("--execute=SELECT 1", args)
        self.assertIn("--host=10.60.2.10", args)
        self.assertNotIn("private$test-password", " ".join(args))
        self.assertEqual(self.run.call_args.kwargs["env"]["MYSQL_PWD"], "private$test-password")
        self.assertIn("never", args)

    def test_existing_aws_host_without_role_is_unchanged(self):
        self.role.unlink()
        self.env.unlink()
        self.execute()
        self.run.assert_not_called()

    def test_retries_unready_database(self):
        self.run.side_effect = [Mock(returncode=1), Mock(returncode=0)]
        self.execute()
        self.assertEqual(self.run.call_count, 2)

    def test_retries_connection_timeout(self):
        self.run.side_effect = [subprocess.TimeoutExpired("mysql", 15), Mock(returncode=0)]
        self.execute()
        self.assertEqual(self.run.call_count, 2)

    def test_blocks_app_when_database_never_becomes_ready(self):
        self.run.return_value = Mock(returncode=1)
        with self.assertRaises(TimeoutError):
            self.execute()

    def test_rejects_mutable_client_image(self):
        (self.root / ".mysql-client-image").write_text("mysql:latest")
        with self.assertRaises(ValueError):
            self.execute()
        self.run.assert_not_called()

    def test_missing_credentials_do_not_run_a_container(self):
        self.env.write_text("DB_URL=jdbc:mysql://10.60.2.10:3306/afternote\nDB_USERNAME=afternote\n")
        with self.assertRaises(ValueError):
            self.execute()
        self.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
