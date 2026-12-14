#!/usr/bin/env python3
"""Exercise the production MySQL config in one disposable local container only."""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile

from validate_mysql import ROOT, model, validate


def run(args, *, env=None, input_text=None, require=True):
    result = subprocess.run([str(x) for x in args], env=env, input=input_text, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    if require and result.returncode:
        raise RuntimeError(f"{args[0]} failed; private SQL/config output suppressed")
    return result


def main():
    suffix = secrets.token_hex(5)
    project, container = "afternote-db-test-" + suffix, "afternote-db-test-" + suffix
    password, root_password = secrets.token_hex(24), secrets.token_hex(24)
    with tempfile.TemporaryDirectory(prefix="afternote-production-db-") as temp:
        root = Path(temp)
        for name in ("compose.yml", "my.cnf"):
            shutil.copyfile(ROOT / "deploy/mysql" / name, root / name)
        (root / "secrets").mkdir(mode=0o700)
        for name, value in (("root-password", root_password), ("app-password", password)):
            file = root / "secrets" / name
            file.write_text(value)
            file.chmod(0o600)
        config = model(root)
        validate(config)
        config["name"] = project
        mysql = config["services"]["mysql"]
        if sys.platform.startswith("linux"):
            # Linux file-secret mounts preserve host UID and 0600 permissions.
            # Match the production installer without making even test secrets world-readable.
            run(["docker", "run", "--rm", "--pull", "never", "--network", "none", "--user", "0",
                 "--mount", f"type=bind,src={root / 'secrets'},dst=/seed", "--entrypoint", "sh", mysql["image"],
                 "-c", 'chown "$(id -u mysql):$(id -g mysql)" /seed/root-password /seed/app-password'])
        mysql["container_name"] = container
        mysql["ports"] = []
        # macOS bind mounts can be case-insensitive. A disposable Docker volume models
        # the case-sensitive Linux root filesystem used by the real DB host.
        mysql["volumes"] = [v for v in mysql["volumes"] if v["target"] not in {"/var/lib/mysql", "/var/lib/mysql-tmp"}]
        mysql["tmpfs"] = ["/var/lib/mysql-tmp:mode=1777"]
        mysql["volumes"].append({"type": "volume", "source": "test-data", "target": "/var/lib/mysql"})
        config["volumes"] = {"test-data": {}}
        config["networks"] = {"default": {"internal": True}}
        config_file = root / "resolved.json"
        config_file.write_text(json.dumps(config))
        compose = ["docker", "compose", "-p", project, "-f", config_file]
        env = os.environ.copy()
        env["MYSQL_PWD"] = password
        def sql(statement, require=True, root_user=False):
            local = env.copy()
            if root_user:
                local["MYSQL_PWD"] = root_password
            return run(["docker", "exec", "-i", "-e", "MYSQL_PWD", container, "mysql", "--no-defaults",
                        "--protocol=TCP", "--host=127.0.0.1", "--ssl-mode=REQUIRED",
                        "--user=" + ("root" if root_user else "afternote"), "--database=afternote", "--batch", "--skip-column-names"],
                       env=local, input_text=statement, require=require)
        try:
            run(compose + ["up", "-d", "--pull", "never", "--wait", "--wait-timeout", "240"])
            result = sql("SELECT @@version,@@character_set_server,@@collation_server,@@global.time_zone,@@lower_case_table_names,@@global.event_scheduler,@@require_secure_transport;\n").stdout.strip().split("\t")
            assert result[0].startswith("8.4.11"), "Pinned server must be MySQL 8.4.11"
            assert result[1:] == ["utf8mb4", "utf8mb4_0900_ai_ci", "+00:00", "0", "OFF", "1"]
            tls = sql("SHOW SESSION STATUS LIKE 'Ssl_cipher';").stdout.strip().split("\t")
            assert len(tls) == 2 and tls[1]
            # A separate client must not authenticate as root over the DB network.
            remote_env = env.copy()
            remote_env["MYSQL_PWD"] = root_password
            denied = run(["docker", "run", "--rm", "--pull", "never", "--network", project + "_default",
                          "-e", "MYSQL_PWD", "--entrypoint", "mysql", mysql["image"], "--no-defaults",
                          "--protocol=TCP", "--host=mysql", "--user=root", "--ssl-mode=REQUIRED", "--execute=SELECT 1"],
                         env=remote_env, require=False)
            assert denied.returncode != 0, "Root must not be reachable from the private DB network"
            sql("CREATE TABLE persist_check(id INT PRIMARY KEY, value VARCHAR(50)); INSERT INTO persist_check VALUES(1,'한글-keep');")
            run(compose + ["stop", "--timeout", "90"])
            run(compose + ["up", "-d", "--pull", "never", "--wait", "--wait-timeout", "180"])
            assert sql("SELECT value FROM persist_check WHERE id=1;").stdout.strip() == "한글-keep"
            host_health = run(["docker", "inspect", container, "--format", "{{.State.Health.Status}}"])
            assert host_health.stdout.strip() == "healthy"
            print("Production MySQL 8.4.11 config, authenticated TLS, charset/UTC, event OFF, health and restart persistence passed.")
        finally:
            run(compose + ["down", "-v", "--remove-orphans"], require=False)


if __name__ == "__main__":
    main()
