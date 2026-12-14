#!/usr/bin/env python3
"""Disposable local Docker round trips. Never uses AWS/NCP credentials or production files."""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]


def run(args, *, env=None, input_text=None, ok=True):
    result = subprocess.run([str(x) for x in args], env=env, input=input_text, text=True,
                            capture_output=True, timeout=600)
    if ok and result.returncode:
        raise RuntimeError(f"{args[0]} failed: {result.stderr[:400]}")
    if ok is False and not result.returncode:
        raise RuntimeError("Expected the unsafe operation to fail")
    return result.stdout.strip()


def main():
    for executable in ("docker", "age", "age-keygen"):
        if not shutil.which(executable):
            raise SystemExit(f"Missing integration dependency: {executable}")
    suffix = secrets.token_hex(5)
    network = "afternote-test-" + suffix
    source, target = "mysql-source-" + suffix, "mysql-target-" + suffix
    redis_source, redis_target = "redis-source-" + suffix, "redis-target-" + suffix
    source_volume, target_volume = "redis-source-data-" + suffix, "redis-target-data-" + suffix
    env = os.environ.copy()
    env["MYSQL_ROOT_PASSWORD"] = secrets.token_hex(24)
    env["MYSQL_ROOT_HOST"] = "%"
    env["MYSQL_DATABASE"] = "afternote"
    env["MYSQL_PWD"] = env["MYSQL_ROOT_PASSWORD"]
    containers = [source, target, redis_source, redis_target]
    run(["docker", "network", "create", "--internal", network])
    try:
        for name in (source, target):
            run(["docker", "run", "-d", "--name", name, "--network", network,
                 "-e", "MYSQL_ROOT_PASSWORD", "-e", "MYSQL_ROOT_HOST", "-e", "MYSQL_DATABASE",
                 "mysql:8.4", "--event-scheduler=OFF"], env=env)
        def sql(container, statement):
            return run(["docker", "exec", "-i", "-e", "MYSQL_PWD", container, "mysql", "-uroot", "-N", "-B", "afternote"],
                       env=env, input_text=statement)
        for name in (source, target):
            for _ in range(90):
                try:
                    sql(name, "SELECT 1;")
                    break
                except RuntimeError:
                    time.sleep(2)
            else:
                raise RuntimeError("Disposable MySQL readiness timeout")
        sql(source, """CREATE TABLE sample(id BIGINT PRIMARY KEY AUTO_INCREMENT, text_value TEXT,
            nullable_value VARCHAR(30), binary_value BLOB, exact_value DECIMAL(20,6),
            moment DATETIME(6), document JSON) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
            INSERT INTO sample VALUES(1,'한글|newline\\nquote\\\'','',X'00017CFF',1.234567,'2026-12-11 12:34:56.123456',JSON_OBJECT('key','값')),
            (2,'second',NULL,NULL,-4.000001,NULL,NULL);
            CREATE TABLE empty_table(id INT PRIMARY KEY);
            CREATE DATABASE return_copy CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;""")
        with tempfile.TemporaryDirectory(prefix="afternote-integration-") as temp:
            temp = Path(temp)
            identity = temp / "identity.txt"
            run(["age-keygen", "-o", identity])
            recipient = run(["age-keygen", "-y", identity])
            # Containerized 8.4 clients avoid dependence on the host MySQL client version.
            bindir = temp / "bin"
            bindir.mkdir()
            wrapper = "#!/usr/bin/env python3\nimport os,sys\nos.execvp('docker',['docker','run','--rm','-i','--network',os.environ['MIGRATION_TEST_NETWORK'],'-e','MYSQL_PWD','mysql:8.4',os.path.basename(sys.argv[0]),*sys.argv[1:]])\n"
            for name in ("mysql", "mysqldump"):
                (bindir / name).write_text(wrapper)
                (bindir / name).chmod(0o700)
            env["PATH"] = str(bindir) + os.pathsep + env["PATH"]
            env["MIGRATION_TEST_NETWORK"] = network
            env["TEST_DB_PASSWORD"] = env["MYSQL_ROOT_PASSWORD"]
            def config(name, host, database, role):
                path = temp / name
                path.write_text(json.dumps({"host": host, "database": database, "user": "root",
                    "password_env": "TEST_DB_PASSWORD", "ssl_mode": "REQUIRED", "role": role}))
                return path
            src = config("source.json", source, "afternote", "source")
            dst = config("target.json", target, "afternote", "restore-target")
            back = config("return.json", source, "return_copy", "restore-target")
            def mysql(*args, ok=True):
                return run(["python3", ROOT / "scripts/migration/mysql.py", *args], env=env, ok=ok)
            first = temp / "first.age"
            mysql("backup", "--connection", src, "--output", first, "--recipient", recipient, "--writes-paused")
            checksum = Path(str(first) + ".sha256").read_text().strip()
            mysql("restore", "--connection", dst, "--archive", first, "--identity", identity,
                  "--sha256", "0" * 64, "--confirm-target", f"{target}:3306/afternote", ok=False)
            mysql("restore", "--connection", dst, "--archive", first, "--identity", identity,
                  "--sha256", checksum, "--confirm-target", f"{target}:3306/afternote")
            # Existing destination must be rejected instead of being wiped/replaced.
            mysql("restore", "--connection", dst, "--archive", first, "--identity", identity,
                  "--sha256", checksum, "--confirm-target", f"{target}:3306/afternote", ok=False)
            manifest = temp / "baseline.json"
            mysql("inventory", "--connection", src, "--output", manifest)
            mysql("verify", "--connection", dst, "--expected", manifest)
            second = temp / "return.age"
            mysql("backup", "--connection", dst, "--output", second, "--recipient", recipient, "--writes-paused")
            mysql("restore", "--connection", back, "--archive", second, "--identity", identity,
                  "--sha256", Path(str(second) + ".sha256").read_text().strip(), "--confirm-target", f"{source}:3306/return_copy")
            mysql("verify", "--connection", back, "--expected", manifest)
            sql(target, "UPDATE sample SET text_value='changed' WHERE id=1;")
            mysql("verify", "--connection", dst, "--expected", manifest, ok=False)
            print("MySQL forward/reverse restore, Unicode/binary/NULL precision, empty tables, mismatch and overwrite checks passed.")

            for name, volume in ((redis_source, source_volume), (redis_target, target_volume)):
                run(["docker", "create", "--name", name, "--network", network, "-v", volume + ":/data",
                     "redis:7.4-alpine", "redis-server", "--appendonly", "yes"])
            run(["docker", "start", redis_source])
            def redis_cli(name, *args):
                return run(["docker", "exec", name, "redis-cli", "--raw", *args])
            for _ in range(30):
                try:
                    if redis_cli(redis_source, "PING") == "PONG":
                        break
                except RuntimeError:
                    pass
                time.sleep(1)
            redis_cli(redis_source, "SET", "persistent", "value")
            redis_cli(redis_source, "SET", "expiring", "value", "EX", "600")
            expiry = redis_cli(redis_source, "PEXPIRETIME", "expiring")
            run(["docker", "stop", redis_source])
            def transfer(*args, ok=True):
                return run(["python3", ROOT / "scripts/migration/redis.py", *args], env=env, ok=ok)
            archive = temp / "redis.age"
            transfer("backup", "--container", redis_source, "--output", archive, "--recipient", recipient)
            transfer("restore", "--container", redis_target, "--archive", archive, "--identity", identity,
                     "--sha256", Path(str(archive) + ".sha256").read_text().strip(), "--confirm-volume", target_volume)
            run(["docker", "start", redis_target])
            for _ in range(30):
                try:
                    if redis_cli(redis_target, "PING") == "PONG":
                        break
                except RuntimeError:
                    pass
                time.sleep(1)
            assert redis_cli(redis_target, "DBSIZE") == "2"
            assert "default" not in run(["docker", "exec", redis_target, "ip", "route"])
            assert redis_cli(redis_target, "GET", "persistent") == "value"
            assert redis_cli(redis_target, "PEXPIRETIME", "expiring") == expiry
            transfer("backup", "--container", redis_target, "--output", temp / "unsafe.age", "--recipient", recipient, ok=False)
            run(["docker", "stop", redis_target])
            transfer("restore", "--container", redis_target, "--archive", archive, "--identity", identity,
                     "--sha256", Path(str(archive) + ".sha256").read_text().strip(), "--confirm-volume", target_volume, ok=False)
            print("Redis multipart AOF, values, absolute expiry and nonempty/running target guards passed.")
    finally:
        for name in containers:
            run(["docker", "rm", "-f", "-v", name], ok=None)
        for volume in (source_volume, target_volume):
            run(["docker", "volume", "rm", volume], ok=None)
        run(["docker", "network", "rm", network], ok=None)


if __name__ == "__main__":
    main()
