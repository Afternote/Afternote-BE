#!/usr/bin/env python3
"""Safety regressions: wrong targets, tampering, overwrite and rehearsal isolation."""
import argparse
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mysql = load("migration_mysql", ROOT / "scripts/migration/mysql.py")
redis = load("migration_redis", ROOT / "scripts/migration/redis.py")
prepare = load("prepare_env", ROOT / "deploy/scripts/prepare-env.py")


class MigrationSafetyTest(unittest.TestCase):
    def test_restore_never_runs_for_source_role_or_unconfirmed_target(self):
        config = {"role": "source", "host": "source", "port": 3306, "database": "afternote"}
        with patch.object(mysql, "run") as run:
            with self.assertRaises(mysql.MigrationError):
                mysql.restore(config, argparse.Namespace(confirm_target="source:3306/afternote"))
            config["role"] = "restore-target"
            with self.assertRaises(mysql.MigrationError):
                mysql.restore(config, argparse.Namespace(confirm_target="another:3306/afternote"))
            run.assert_not_called()

    def test_tampered_archive_is_rejected_before_decrypt_or_sql(self):
        with tempfile.TemporaryDirectory() as root:
            archive = Path(root) / "backup.age"
            archive.write_bytes(b"corrupt")
            config = {"role": "restore-target", "host": "target", "database": "afternote"}
            args = argparse.Namespace(confirm_target="target:3306/afternote", archive=archive, sha256="0" * 64)
            with patch.object(mysql, "run") as run:
                with self.assertRaises(mysql.MigrationError):
                    mysql.restore(config, args)
                run.assert_not_called()

    def test_backup_requires_operator_to_pause_writes(self):
        with patch.object(mysql, "run") as run:
            with self.assertRaises(mysql.MigrationError):
                mysql.backup({}, argparse.Namespace(writes_paused=False))
            run.assert_not_called()

    def test_verification_catches_equal_counts_with_changed_content(self):
        before = {"format": 1, "tables": {"users": {"rows": 2, "data_sha256": "a"}}}
        after = {"tables": {"users": {"rows": 2, "data_sha256": "b"}}}
        with self.assertRaises(mysql.MigrationError):
            mysql.compare(before, after)

    def test_mysql_config_requires_tls_and_external_password(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "connection.json"
            config = {"host": "db", "database": "afternote", "user": "backup", "password_env": "TEST_MIGRATION_PASSWORD", "role": "source"}
            with patch.dict(os.environ, {"TEST_MIGRATION_PASSWORD": "secret"}):
                path.write_text(json.dumps({**config, "ssl_mode": "DISABLED"}))
                with self.assertRaises(mysql.MigrationError):
                    mysql.load_connection(path)
                path.write_text(json.dumps(config))
                self.assertEqual(mysql.load_connection(path)["host"], "db")
                args = mysql.command(config, "mysql")
                self.assertNotIn("secret", " ".join(args))
                self.assertEqual(args[1], "--no-defaults")

    def test_running_redis_is_not_stopped_or_backed_up(self):
        with patch.object(redis, "run", return_value=json.dumps([{"State": {"Running": True}}])) as run:
            with self.assertRaises(redis.MigrationError):
                redis.stopped_volume("production-redis")
            self.assertEqual(run.call_count, 1)

    def test_redis_archive_rejects_traversal_and_symlinks(self):
        for name, kind in [("../escape", tarfile.REGTYPE), ("/escape", tarfile.REGTYPE), ("appendonlydir/link", tarfile.SYMTYPE)]:
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode="w") as archive:
                info = tarfile.TarInfo(name)
                info.type = kind
                archive.addfile(info)
            stream.seek(0)
            with tarfile.open(fileobj=stream) as archive:
                with self.assertRaises(redis.MigrationError):
                    redis.safe_members(archive)


class EnvironmentSafetyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file = Path(self.temp.name) / "deployment.env"
        self.fields = {"DB_URL": "jdbc:mysql://ncp-db:3306/afternote", "DB_USERNAME": "app", "DB_PASSWORD": "secret",
                       "JWT_SECRET": "secret", "CHACHA20_SECRET_KEY": "secret", "AWS_S3_BUCKET": "existing-bucket",
                       "AWS_ACCESS_KEY": "secret", "AWS_SECRET_KEY": "secret", "SPRING_PROFILES_ACTIVE": "prod"}
        self.fields["REDIS_IMAGE"] = "redis@sha256:" + "b" * 64
        self.digest = "hwanggyuun/afternote-server@sha256:" + "a" * 64

    def write(self):
        self.file.write_text("\n".join(f"{k}={v}" for k, v in self.fields.items()) + "\n")

    def test_wrong_db_host_leaves_file_unchanged(self):
        self.write()
        original = self.file.read_bytes()
        with self.assertRaises(ValueError):
            prepare.prepare(self.file, self.digest, "aws-db", "ncp-production")
        self.assertEqual(self.file.read_bytes(), original)

    def test_mutable_image_is_rejected(self):
        self.write()
        with self.assertRaises(ValueError):
            prepare.prepare(self.file, "hwanggyuun/afternote-server:latest", "ncp-db", "ncp-production")

    def test_rehearsal_environment_cannot_be_deployed_as_production(self):
        self.fields["APP_SCHEDULING_ENABLED"] = "false"
        self.write()
        with self.assertRaises(ValueError):
            prepare.prepare(self.file, self.digest, "ncp-db", "ncp-production")

    def test_prepare_preserves_s3_and_sets_private_environment_file(self):
        self.write()
        prepare.prepare(self.file, self.digest, "ncp-db", "ncp-production")
        self.assertIn("AWS_S3_BUCKET=existing-bucket", self.file.read_text())
        self.assertIn("DEPLOY_ENVIRONMENT_ID=ncp-production", self.file.read_text())
        self.assertIn("APP_IMAGE=" + self.digest, self.file.read_text())
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
