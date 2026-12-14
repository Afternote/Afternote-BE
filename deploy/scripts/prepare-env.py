#!/usr/bin/env python3
"""Validate a selected deployment environment without printing its values."""
import argparse
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlparse


def prepare(path, image, expected_host, target):
    if target not in {"aws-production", "ncp-production"}:
        raise ValueError("Unknown deployment environment")
    if not re.fullmatch(r"[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}", image):
        raise ValueError("APP_IMAGE must be a repository@sha256 digest")
    text = Path(path).read_text()
    fields = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or key in fields:
            raise ValueError("Malformed or duplicated environment field")
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        fields[key] = value
    required = {"DB_URL", "DB_USERNAME", "DB_PASSWORD", "JWT_SECRET", "CHACHA20_SECRET_KEY",
                "AWS_S3_BUCKET", "AWS_ACCESS_KEY", "AWS_SECRET_KEY", "SPRING_PROFILES_ACTIVE", "REDIS_IMAGE"}
    if any(not fields.get(key) for key in required):
        raise ValueError("Required environment fields are missing or empty")
    if not re.fullmatch(r"[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}", fields["REDIS_IMAGE"]):
        raise ValueError("Pin the source Redis image digest before deployment")
    if not expected_host or urlparse(fields["DB_URL"].removeprefix("jdbc:")).hostname != expected_host:
        raise ValueError("DB_URL does not match EXPECTED_DB_HOST")
    if fields["SPRING_PROFILES_ACTIVE"] != "prod":
        raise ValueError("Production deployment requires the prod profile")
    if fields.get("APP_SCHEDULING_ENABLED", "true").lower() != "true":
        raise ValueError("Production deployment cannot use disabled rehearsal scheduling")
    kept = [line for line in text.splitlines()
            if line.partition("=")[0].strip() not in {"APP_IMAGE", "DEPLOY_ENVIRONMENT_ID"}]
    os.chmod(path, 0o600)
    Path(path).write_text("\n".join(kept) + f"\nAPP_IMAGE={image}\nDEPLOY_ENVIRONMENT_ID={target}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file")
    parser.add_argument("--image", required=True)
    parser.add_argument("--expected-db-host", required=True)
    parser.add_argument("--environment", required=True)
    args = parser.parse_args()
    try:
        prepare(args.file, args.image, args.expected_db_host, args.environment)
    except (ValueError, OSError):
        print("Environment validation failed: check fields, DB target, profile and digest. Values suppressed.", file=sys.stderr)
        sys.exit(1)
