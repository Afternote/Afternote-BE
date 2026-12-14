#!/usr/bin/env python3
"""Encrypted, offline Redis 7.4 volume transfer (RDB + multipart AOF + TTLs).

Never stops a container, flushes Redis, or overwrites a populated destination.
Run on each host's Docker daemon. Only named /data volumes are supported.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile


class MigrationError(Exception):
    pass


def run(args, *, stdin=None, stdout=None):
    result = subprocess.run(args, stdin=stdin, stdout=stdout if stdout is not None else subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=600)
    if result.returncode:
        raise MigrationError(f"{Path(args[0]).name} failed; private output suppressed")
    return result.stdout.decode() if stdout is None else None


def stopped_volume(container):
    info = json.loads(run(["docker", "inspect", container]))[0]
    if info["State"]["Running"]:
        raise MigrationError("Redis container must already be stopped; this tool never stops production")
    mounts = [m for m in info["Mounts"] if m["Destination"] == "/data"]
    if len(mounts) != 1 or mounts[0]["Type"] != "volume":
        raise MigrationError("Expected exactly one named Redis volume mounted at /data")
    version = run(["docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
                   "--entrypoint", "redis-server", info["Image"], "--version"])
    match = re.search(r"v=(7\.4\.\d+)", version)
    if not match:
        raise MigrationError("This transfer path requires Redis 7.4; review other versions first")
    return mounts[0]["Name"], info["Image"], match.group(1)


def helper(image, volume, readonly):
    mount = f"type=volume,src={volume},dst=/transfer" + (",readonly" if readonly else "")
    return ["docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
            "--mount", mount, "--entrypoint", "sh", image]


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_members(archive):
    for member in archive.getmembers():
        path = PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts or not (member.isfile() or member.isdir()):
            raise MigrationError("Unsafe Redis archive member")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["backup", "restore"])
    parser.add_argument("--container", required=True)
    parser.add_argument("--output")
    parser.add_argument("--recipient")
    parser.add_argument("--archive")
    parser.add_argument("--identity")
    parser.add_argument("--sha256")
    parser.add_argument("--confirm-volume")
    args = parser.parse_args()
    required = ["output", "recipient"] if args.operation == "backup" else ["archive", "identity", "sha256", "confirm_volume"]
    for field in required:
        if not getattr(args, field):
            parser.error(f"--{field.replace('_', '-')} required")
    volume, image, version = stopped_volume(args.container)
    with tempfile.TemporaryDirectory(prefix="afternote-redis-") as root:
        root = Path(root)
        if args.operation == "backup":
            output = Path(args.output)
            if output.exists() or Path(str(output) + ".sha256").exists():
                raise MigrationError("Backup output already exists")
            payload = root / "redis-data.tar"
            with payload.open("xb") as file:
                os.chmod(payload, 0o600)
                run(helper(image, volume, True) + ["-c", "tar -C /transfer -cf - ."], stdout=file)
            with tarfile.open(payload) as tar:
                safe_members(tar)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"format": 1, "redis_version": version, "volume": volume,
                                             "payload_sha256": sha256(payload)}))
            bundle = root / "bundle.tar.gz"
            with tarfile.open(bundle, "w:gz") as tar:
                tar.add(payload, arcname=payload.name)
                tar.add(manifest, arcname=manifest.name)
            encrypted = root / "bundle.age"
            run(["age", "--encrypt", "--recipient", args.recipient, "--output", str(encrypted), str(bundle)])
            with output.open("xb") as file, encrypted.open("rb") as source:
                os.chmod(output, 0o600)
                shutil.copyfileobj(source, file)
            with Path(str(output) + ".sha256").open("x") as file:
                file.write(sha256(output) + "\n")
            print("Encrypted offline Redis backup created; source volume was mounted read-only.")
        else:
            if args.confirm_volume != volume:
                raise MigrationError("--confirm-volume must exactly match the stopped container's /data volume")
            if sha256(args.archive) != args.sha256:
                raise MigrationError("Archive checksum mismatch")
            # find works without depending on shell glob behavior for dotfiles.
            if run(helper(image, volume, True) + ["-c", "find /transfer -mindepth 1 -maxdepth 1 -print -quit"]).strip():
                raise MigrationError("Restore target volume must be empty; no files are deleted automatically")
            bundle = root / "bundle.tar.gz"
            run(["age", "--decrypt", "--identity", args.identity, "--output", str(bundle), args.archive])
            with tarfile.open(bundle, "r:gz") as tar:
                members = tar.getmembers()
                if {m.name for m in members} != {"redis-data.tar", "manifest.json"} or len(members) != 2 or any(not m.isfile() for m in members):
                    raise MigrationError("Unexpected backup members")
                for member in members:
                    with tar.extractfile(member) as source, (root / member.name).open("xb") as target:
                        shutil.copyfileobj(source, target)
            manifest = json.loads((root / "manifest.json").read_text())
            payload = root / "redis-data.tar"
            if manifest["format"] != 1 or manifest["redis_version"] != version or manifest["payload_sha256"] != sha256(payload):
                raise MigrationError("Redis version or payload checksum mismatch")
            with tarfile.open(payload) as tar:
                safe_members(tar)
            with payload.open("rb") as source:
                run(helper(image, volume, False)[:2] + ["-i"] + helper(image, volume, False)[2:] +
                    ["-c", "tar -C /transfer -xf -"], stdin=source)
            print("Redis files restored offline. Start Redis only, then verify loading/AOF/TTL before the app.")


if __name__ == "__main__":
    try:
        main()
    except (MigrationError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired, tarfile.TarError) as error:
        print(str(error) if isinstance(error, MigrationError) else "Redis transfer failed; private output suppressed.", file=sys.stderr)
        sys.exit(1)
