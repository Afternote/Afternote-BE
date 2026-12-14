#!/usr/bin/env python3
"""Portable MySQL logical backup, empty-target restore and content verification.

Requires mysql/mysqldump 8.4 and age. No AWS/NCP API or implicit service stop.
Passwords are read from the named environment variable, never command arguments.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile


class MigrationError(Exception):
    pass


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9_]+", value):
        raise MigrationError("Only ASCII letters, digits and underscores are allowed in identifiers")
    return f"`{value}`"


def load_connection(path):
    config = json.loads(Path(path).read_text())
    for key in ("host", "database", "user", "password_env", "role"):
        if not config.get(key):
            raise MigrationError(f"Missing connection field: {key}")
    identifier(config["database"])
    if config["database"].lower() in {"mysql", "sys", "performance_schema", "information_schema"}:
        raise MigrationError("System databases are not migration targets")
    if config.get("ssl_mode", "REQUIRED") not in {"REQUIRED", "VERIFY_CA", "VERIFY_IDENTITY"}:
        raise MigrationError("TLS is required")
    if not os.environ.get(config["password_env"]):
        raise MigrationError("Set the password environment variable named by the connection file")
    return config


def destination(config):
    return f"{config['host']}:{config.get('port', 3306)}/{config['database']}"


def command(config, executable):
    args = [executable, "--no-defaults", "--default-character-set=utf8mb4", "--protocol=TCP", f"--host={config['host']}",
            f"--port={int(config.get('port', 3306))}", f"--user={config['user']}",
            f"--ssl-mode={config.get('ssl_mode', 'REQUIRED')}"]
    if config.get("ssl_ca"):
        args.append(f"--ssl-ca={config['ssl_ca']}")
    if executable == "mysql":
        args += ["--connect-timeout=10", "--batch", "--raw", "--skip-column-names",
                 f"--database={config['database']}"]
    return args


def environment(config):
    env = os.environ.copy()
    env["MYSQL_PWD"] = os.environ[config["password_env"]]
    return env


def run(args, *, config=None, input_text=None, stdin=None, stdout=None):
    # Stderr can contain SQL/data. Do not relay it to console/CI logs.
    result = subprocess.run(args, env=environment(config) if config else None,
                            input=input_text.encode() if input_text is not None else None,
                            stdin=stdin, stdout=stdout if stdout is not None else subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=600)
    if result.returncode:
        raise MigrationError(f"{Path(args[0]).name} failed (exit {result.returncode}); no secret/SQL output logged")
    return result.stdout.decode() if stdout is None else None


def query(config, sql):
    return run(command(config, "mysql"), config=config,
               input_text="SET SESSION TRANSACTION READ ONLY; SET SESSION MAX_EXECUTION_TIME=30000; "
                          "SET SESSION time_zone='+00:00';\n" + sql)


def inspect(config):
    version = query(config, "SELECT VERSION();").strip()
    if not version.startswith("8.4."):
        raise MigrationError("This migration path requires MySQL 8.4 on both sides")
    server_uuid = query(config, "SELECT @@server_uuid;").strip()
    extras = query(config, "SELECT (SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE())"
                           "+(SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=DATABASE())"
                           "+(SELECT COUNT(*) FROM information_schema.EVENTS WHERE EVENT_SCHEMA=DATABASE());").strip()
    if extras != "0":
        raise MigrationError("Review triggers/routines/events before migrating; their verification is not implemented")
    tables = []
    for line in query(config, "SELECT TABLE_NAME,COALESCE(ENGINE,''),TABLE_TYPE FROM information_schema.TABLES "
                             "WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME;").splitlines():
        name, engine, kind = line.split("\t")
        if kind != "BASE TABLE" or engine != "InnoDB":
            raise MigrationError("Only InnoDB base tables are supported; review views/nontransactional tables first")
        identifier(name)
        tables.append(name)
    # Build a single read-only snapshot for every table's counts and content hashes.
    statements = ["START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY;"]
    schemas = {}
    for table in tables:
        columns = query(config, "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                                f"WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='{table}' ORDER BY ORDINAL_POSITION;").splitlines()
        values = [f"IF({identifier(c)} IS NULL,'N',CONCAT('V',HEX({identifier(c)})))" for c in columns]
        statements += [f"SELECT '#TABLE','{table}';",
                       f"SELECT SHA2(CONCAT_WS('|',{','.join(values)}),256) AS row_hash "
                       f"FROM {identifier(table)} ORDER BY row_hash;"]
        # SHOW CREATE is escaped by mysql (without --raw) to keep multiline DDL on one line.
        args = [a for a in command(config, "mysql") if a != "--raw"]
        ddl = run(args, config=config, input_text=f"SHOW CREATE TABLE {identifier(table)};").strip()
        schemas[table] = hashlib.sha256(ddl.encode()).hexdigest()
    statements.append("COMMIT;")
    output = query(config, "\n".join(statements))
    result = {}
    current = None
    for line in output.splitlines():
        if line.startswith("#TABLE\t"):
            current = line.split("\t")[1]
            result[current] = {"rows": 0, "schema_sha256": schemas[current], "data_sha256": hashlib.sha256()}
        else:
            if current is None or not re.fullmatch(r"[0-9a-f]{64}", line):
                raise MigrationError("Unexpected inventory response")
            result[current]["rows"] += 1
            result[current]["data_sha256"].update((line + "\n").encode())
    for table in result.values():
        table["data_sha256"] = table["data_sha256"].hexdigest()
    return {"format": 1, "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "source": destination(config), "database": config["database"], "server_uuid": server_uuid,
            "mysql_version": version, "tables": result}


def compare(expected, actual):
    if expected.get("format") != 1 or expected["tables"] != actual["tables"]:
        raise MigrationError("Verification failed: table schema, row count or content hashes differ")


def save_json(path, data):
    with Path(path).open("x") as file:
        os.chmod(path, 0o600)
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def backup(config, args):
    if not args.writes_paused:
        raise MigrationError("Pause application writes/DDL, then explicitly pass --writes-paused")
    output = Path(args.output)
    if output.exists() or Path(str(output) + ".sha256").exists():
        raise MigrationError("Backup output already exists")
    if "8.4." not in run(["mysqldump", "--version"]):
        raise MigrationError("Use mysqldump 8.4, matching the server major version")
    with tempfile.TemporaryDirectory(prefix="afternote-mysql-") as work:
        work = Path(work)
        before = inspect(config)
        dump = work / "mysql.sql"
        with dump.open("xb") as file:
            os.chmod(dump, 0o600)
            run(command(config, "mysqldump") + ["--single-transaction", "--skip-lock-tables",
                "--skip-add-drop-table", "--no-tablespaces", "--set-gtid-purged=OFF",
                "--column-statistics=0", "--hex-blob", "--routines", "--events", "--triggers",
                "--default-character-set=utf8mb4", config["database"]], config=config, stdout=file)
        compare(before, inspect(config))
        save_json(work / "manifest.json", before)
        bundle = work / "bundle.tar.gz"
        with tarfile.open(bundle, "w:gz") as archive:
            archive.add(dump, arcname="mysql.sql")
            archive.add(work / "manifest.json", arcname="manifest.json")
        # Complete encryption before publishing the final path; never overwrite an existing backup.
        encrypted = work / "bundle.age"
        run(["age", "--encrypt", "--recipient", args.recipient, "--output", str(encrypted), str(bundle)])
        with output.open("xb") as file:
            os.chmod(output, 0o600)
            with encrypted.open("rb") as source:
                import shutil
                shutil.copyfileobj(source, file)
        digest = file_sha256(output)
        with Path(str(output) + ".sha256").open("x") as file:
            file.write(digest + "\n")
    print("Encrypted backup created; keep the checksum and age identity separately.")


def restore(config, args):
    if config["role"] != "restore-target" or args.confirm_target != destination(config):
        raise MigrationError("Restore requires role=restore-target and exact --confirm-target host:port/database")
    archive = Path(args.archive)
    if file_sha256(archive) != args.sha256:
        raise MigrationError("Archive checksum mismatch; no target data changed")
    with tempfile.TemporaryDirectory(prefix="afternote-restore-") as work:
        work = Path(work)
        bundle = work / "bundle.tar.gz"
        run(["age", "--decrypt", "--identity", args.identity, "--output", str(bundle), str(archive)])
        with tarfile.open(bundle, "r:gz") as tar:
            members = tar.getmembers()
            if {m.name for m in members} != {"mysql.sql", "manifest.json"} or len(members) != 2 or any(not m.isfile() for m in members):
                raise MigrationError("Unexpected archive members")
            for member in members:
                with tar.extractfile(member) as source, (work / member.name).open("xb") as target:
                    os.chmod(work / member.name, 0o600)
                    import shutil
                    shutil.copyfileobj(source, target)
        expected = json.loads((work / "manifest.json").read_text())
        # Reject the original host/port/database unless an operator explicitly selected a new address.
        if expected["source"] == destination(config):
            raise MigrationError("Source and restore target are identical")
        actual = inspect(config)
        if expected["server_uuid"] == actual["server_uuid"] and expected["database"] == actual["database"]:
            raise MigrationError("Source and target identify the same MySQL server/database")
        if actual["tables"]:
            raise MigrationError("Restore target must have no tables; existing data is never cleared automatically")
        if query(config, "SELECT @@GLOBAL.event_scheduler;").strip() != "OFF":
            raise MigrationError("Target event_scheduler must be OFF during restore")
        with (work / "mysql.sql").open("rb") as source:
            run(command(config, "mysql") + ["--binary-mode"], config=config, stdin=source,
                stdout=subprocess.DEVNULL)
        compare(expected, inspect(config))
    print("Restore verified: schemas, row counts and row-content hashes match.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["inventory", "backup", "restore", "verify"])
    parser.add_argument("--connection", required=True)
    parser.add_argument("--output")
    parser.add_argument("--expected", help="inventory JSON for verify")
    parser.add_argument("--recipient")
    parser.add_argument("--writes-paused", action="store_true")
    parser.add_argument("--archive")
    parser.add_argument("--identity")
    parser.add_argument("--sha256")
    parser.add_argument("--confirm-target")
    args = parser.parse_args()
    needed = {"inventory": ["output"], "backup": ["output", "recipient"],
              "restore": ["archive", "identity", "sha256", "confirm_target"], "verify": ["expected"]}
    for field in needed[args.operation]:
        if not getattr(args, field):
            parser.error(f"--{field.replace('_', '-')} is required")
    config = load_connection(args.connection)
    if args.operation == "inventory":
        manifest = inspect(config)
        save_json(args.output, manifest)
        print(f"Inventory saved: {len(manifest['tables'])} tables, {sum(t['rows'] for t in manifest['tables'].values())} rows")
    elif args.operation == "backup":
        backup(config, args)
    elif args.operation == "restore":
        restore(config, args)
    else:
        compare(json.loads(Path(args.expected).read_text()), inspect(config))
        print("Verification passed.")


if __name__ == "__main__":
    try:
        main()
    except (MigrationError, OSError, ValueError, KeyError, TypeError, tarfile.TarError, subprocess.TimeoutExpired) as error:
        # Do not print arbitrary third-party exceptions/config values containing credentials.
        print(str(error) if isinstance(error, MigrationError) else "Migration tool failed; check dependencies and private configuration.", file=sys.stderr)
        sys.exit(1)
