#!/usr/bin/env python3
"""Inspect fully resolved Compose models without reading production environment files."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
env = os.environ.copy()
env.update({"APP_IMAGE": "hwanggyuun/afternote-server@sha256:" + "a" * 64,
            "REDIS_IMAGE": "redis@sha256:" + "b" * 64,
            "REHEARSAL_DB_PASSWORD": "disposable", "REHEARSAL_DB_ROOT_PASSWORD": "disposable",
            "JWT_SECRET": "disposable", "CHACHA20_SECRET_KEY": "disposable"})


def model(file):
    return json.loads(subprocess.check_output(["docker", "compose", "--profile", "app", "-f", str(file),
                                              "config", "--format", "json"], env=env))


rehearsal = model(ROOT / "deploy/rehearsal/compose.yml")
assert rehearsal["networks"]["isolated"]["internal"] is True
for service in rehearsal["services"].values():
    assert set(service["networks"]) == {"isolated"}
    assert all(port["host_ip"] == "127.0.0.1" for port in service.get("ports", []))
    assert not service.get("env_file")
app = rehearsal["services"]["app"]["environment"]
assert app["APP_SCHEDULING_ENABLED"] == "false"
assert app["AWS_ACCESS_KEY"] == app["AWS_SECRET_KEY"] == "rehearsal-invalid"
assert app["FIREBASE_SERVICE_ACCOUNT_JSON"] == app["SENTRY_DSN"] == ""
assert app["SPRING_MAIL_HOST"] == "127.0.0.1"
assert app["DB_URL"].startswith("jdbc:mysql://mysql:3306/")
with tempfile.TemporaryDirectory(prefix="afternote-compose-model-") as root:
    root = Path(root)
    shutil.copyfile(ROOT / "deploy/docker-compose.yml", root / "compose.yml")
    (root / ".env").write_text("")
    production = model(root / "compose.yml")
    assert production["services"]["afternote-server"]["image"] == env["APP_IMAGE"]
    for name in ("nginx", "afternote-server", "afternote-redis"):
        logging = production["services"][name]["logging"]
        assert logging["driver"] == "json-file" and logging["options"]["max-file"] == "3"
print("Compose production digest/logging and rehearsal network/credential isolation checks passed.")
