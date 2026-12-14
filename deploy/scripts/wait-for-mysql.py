#!/usr/bin/env python3
"""NCP app boot gate: authenticate to the private MySQL DB before Compose starts."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlparse


def read_env(path):
    result = {}
    for line in Path(path).read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep:
            raise ValueError("Malformed deployment environment")
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        result[key.strip()] = value
    return result


def wait(path, timeout, role_file=Path("/etc/afternote/role"), run=subprocess.run,
         sleep=time.sleep, monotonic=time.monotonic):
    # 기존 AWS 호스트의 기동 방식은 유지한다. NCP 앱 설치 시 role=app을 기록한다.
    if not role_file.exists() or role_file.read_text().strip() != "app":
        print("NCP MySQL boot gate is not configured for this host.")
        return
    values = read_env(path)
    image = Path(path).parent.joinpath(".mysql-client-image").read_text().strip()
    if not re.fullmatch(r"mysql@sha256:[0-9a-f]{64}", image):
        raise ValueError("Pinned MySQL client image is required")
    url = urlparse(values["DB_URL"].removeprefix("jdbc:"))
    if not url.hostname or not url.path.strip("/") or not values.get("DB_PASSWORD") or not values.get("DB_USERNAME"):
        raise ValueError("DB connection fields are incomplete")
    env = os.environ.copy()
    env["MYSQL_PWD"] = values["DB_PASSWORD"]
    args = ["docker", "run", "--rm", "--pull", "never", "--network", "host", "-e", "MYSQL_PWD",
            "--entrypoint", "mysql", image, "--no-defaults", "--protocol=TCP", "--connect-timeout=5",
            "--ssl-mode=REQUIRED", f"--host={url.hostname}", f"--port={url.port or 3306}",
            f"--user={values['DB_USERNAME']}", f"--database={url.path.strip('/')}",
            "--skip-column-names", "--execute=SELECT 1"]
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            result = run(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
            ready = result.returncode == 0
        except subprocess.TimeoutExpired:
            ready = False
        if ready:
            print("Private MySQL authenticated readiness check passed.")
            return
        sleep(5)
    raise TimeoutError("Private MySQL is not ready; application startup was blocked")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    try:
        wait(args.env_file, args.timeout)
    except (OSError, ValueError, KeyError, TimeoutError, subprocess.TimeoutExpired):
        print("MySQL readiness check failed. Values suppressed; application was not started.", file=sys.stderr)
        sys.exit(1)
