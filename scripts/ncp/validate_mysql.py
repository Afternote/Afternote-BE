#!/usr/bin/env python3
"""Validate DB Compose using disposable config files; no server/container startup."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def model(root):
    env = os.environ.copy()
    env.update(MYSQL_IMAGE=(ROOT / "deploy/ncp/mysql-image.txt").read_text().strip(), MYSQL_BIND_IP="10.60.2.10")
    return json.loads(subprocess.check_output(["docker", "compose", "-f", str(root / "compose.yml"), "config", "--format", "json"], env=env))


def validate(config):
    mysql = config["services"]["mysql"]
    assert mysql["restart"] == "no", "Docker must not bypass the encrypted mount startup gate"
    assert "@sha256:" in mysql["image"]
    assert mysql["ports"][0]["host_ip"] == "10.60.2.10"
    assert mysql["environment"]["MYSQL_ROOT_HOST"] == "localhost"
    assert "MYSQL_ROOT_PASSWORD" not in mysql["environment"] and "MYSQL_PASSWORD" not in mysql["environment"]
    assert mysql["environment"]["MYSQL_ROOT_PASSWORD_FILE"] == "/run/secrets/mysql_root_password"
    assert mysql["logging"]["driver"] == "json-file"
    assert mysql["stop_grace_period"] in {"1m30s", "90s"}
    assert any(v["target"] == "/var/lib/mysql" and v["type"] == "bind" for v in mysql["volumes"])
    for target in ("/var/lib/mysql", "/var/lib/mysql-tmp"):
        volume = next(v for v in mysql["volumes"] if v["target"] == target)
        # Compose JSON omits false values; short-syntax/default creation appears as true.
        assert volume.get("bind", {}).get("create_host_path", False) is False


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="afternote-mysql-model-") as temp:
        root = Path(temp)
        shutil.copyfile(ROOT / "deploy/mysql/compose.yml", root / "compose.yml")
        shutil.copyfile(ROOT / "deploy/mysql/my.cnf", root / "my.cnf")
        (root / "secrets").mkdir()
        (root / "secrets/root-password").write_text("test-only")
        (root / "secrets/app-password").write_text("test-only")
        validate(model(root))
    print("MySQL private binding, secret-file configuration, persistence and shutdown model checks passed.")
