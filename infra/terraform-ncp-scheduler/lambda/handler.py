"""EventBridge -> Lambda -> NCP VPC server control. SSM app relay unlocks the private DB; Lambda itself has no SSH/DB access.

Disabled by default. Credentials are fetched from SSM SecureString at invocation.
All network dependencies are injected in tests; tests never start/stop real VMs.
"""
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo


class ControlError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    app_id: str
    db_id: str
    public_ip: str
    health_url: str
    parameter: str
    alert_topic: str
    project: str = "afternote"
    legacy_start: str = "afternote-start-env"
    legacy_stop: str = "afternote-stop-env"

    relay_id: str = ""
    unlock_document: str = "afternote-ncp-unlock-mysql"
    relay_role: str = "afternote-ncp-unlock-relay"

    @classmethod
    def from_env(cls):
        value = cls(os.environ["NCP_APP_INSTANCE_ID"], os.environ["NCP_DB_INSTANCE_ID"],
                    os.environ["APP_PUBLIC_IP"], os.environ["APP_HEALTH_URL"],
                    os.environ["CREDENTIALS_PARAMETER"], os.environ["ALERT_TOPIC_ARN"],
                    os.environ.get("PROJECT_NAME", "afternote"),
                    os.environ.get("LEGACY_START_SCHEDULE", "afternote-start-env"),
                    os.environ.get("LEGACY_STOP_SCHEDULE", "afternote-stop-env"),
                    os.environ.get("UNLOCK_RELAY_ID", ""), os.environ.get("UNLOCK_DOCUMENT", ""),
                    os.environ.get("UNLOCK_RELAY_ROLE", ""))
        if not value.app_id.isdigit() or not value.db_id.isdigit() or value.app_id == value.db_id:
            raise ControlError("Distinct NCP instance IDs are required")
        ipaddress.IPv4Address(value.public_ip)
        parsed = urllib.parse.urlparse(value.health_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.port not in (None, 443) or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ControlError("Health URL must be an HTTPS URL on port 443 without credentials/query")
        if not value.parameter.startswith("/") or not re.fullmatch(r"[a-z][a-z0-9-]{2,15}", value.project):
            raise ControlError("Invalid control configuration")
        if (not re.fullmatch(r"mi-[0-9a-f]{17}", value.relay_id)
                or value.unlock_document != value.project + "-ncp-unlock-mysql"
                or value.relay_role != value.project + "-ncp-unlock-relay"):
            raise ControlError("The fixed SSM unlock relay must be registered before enabling control")
        return value


class NcpClient:
    ALLOWED = {"getServerInstanceDetail", "startServerInstances", "stopServerInstances"}

    def __init__(self, credentials, opener=urllib.request.urlopen, epoch=time.time):
        self.access = credentials["access_key"]
        self.secret = credentials["secret_key"]
        if not isinstance(self.access, str) or not isinstance(self.secret, str) or not self.access or not self.secret:
            raise ControlError("NCP credentials are incomplete")
        self.opener, self.epoch = opener, epoch

    def call(self, action, **params):
        if action not in self.ALLOWED:
            raise ControlError("NCP operation is not allowed")
        query = urllib.parse.urlencode({"regionCode": "KR", "responseFormatType": "json", **params})
        path = f"/vserver/v2/{action}?{query}"
        stamp = str(int(self.epoch() * 1000))
        signature = base64.b64encode(hmac.new(self.secret.encode(),
            f"GET {path}\n{stamp}\n{self.access}".encode(), hashlib.sha256).digest()).decode()
        request = urllib.request.Request("https://ncloud.apigw.ntruss.com" + path, headers={
            "x-ncp-apigw-timestamp": stamp, "x-ncp-iam-access-key": self.access,
            "x-ncp-apigw-signature-v2": signature})
        try:
            with self.opener(request, timeout=10) as response:
                body = json.load(response)
            result = body[action + "Response"]
            if str(result["returnCode"]) != "0":
                raise ControlError(f"NCP {action} rejected the request")
            return result
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError) as error:
            # Do not relay response bodies, headers, credentials or signatures to logs/SNS.
            raise ControlError(f"NCP {action} failed ({type(error).__name__})") from None

    def detail(self, instance):
        result = self.call("getServerInstanceDetail", serverInstanceNo=instance)
        servers = result.get("serverInstanceList", [])
        if len(servers) != 1:
            raise ControlError("Expected exactly one NCP server")
        return servers[0]

    def change(self, instance, target):
        action = "startServerInstances" if target == "RUN" else "stopServerInstances"
        # Standard stop only. No interrupt/force-stop/reboot API is exposed.
        return self.call(action, **{"serverInstanceNoList.1": instance})


def validate_server(server, instance, name):
    if str(server.get("serverInstanceNo")) != instance or server.get("serverName") != name or server.get("regionCode") != "KR":
        raise ControlError("NCP server identity does not match the configured target")
    if server.get("serverSpecCode") != "c2-g3a":
        raise ControlError("Unexpected NCP server specification")


def ensure(client, instance, name, target, deadline, clock, sleep):
    deadline = min(deadline, clock() + 300)
    requested = False
    while clock() < deadline:
        server = client.detail(instance)
        validate_server(server, instance, name)
        status = server.get("serverInstanceStatus", {}).get("code")
        operation = server.get("serverInstanceOperation", {}).get("code")
        if status in {"TERMT", "FSTOP", "SD_FL", "RS_FL", "ST_FL"}:
            raise ControlError(f"NCP target is in failed state {status}")
        if status == target and operation == "NULL":
            return
        opposite = "NSTOP" if target == "RUN" else "RUN"
        if not requested and status == opposite and operation == "NULL":
            client.change(instance, target)
            requested = True
        # START/SHTDN and other in-flight operations are observed, never interrupted.
        sleep(5)
    raise ControlError(f"Timed out waiting for NCP target {target}; no force action attempted")


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connect to the selected NCP public IP while verifying the real domain certificate."""
    def __init__(self, domain, public_ip):
        super().__init__(domain, timeout=5, context=ssl.create_default_context())
        self.public_ip = public_ip

    def connect(self):
        sock = socket.create_connection((self.public_ip, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


def health(settings):
    parsed = urllib.parse.urlparse(settings.health_url)
    connection = PinnedHTTPSConnection(parsed.hostname, settings.public_ip)
    try:
        connection.request("GET", parsed.path or "/actuator/health")
        response = connection.getresponse()
        return response.status == 200 and json.loads(response.read(65536)).get("status") == "UP"
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def require_legacy_disabled(scheduler, settings):
    for name in (settings.legacy_start, settings.legacy_stop):
        try:
            result = scheduler.get_schedule(Name=name, GroupName="default")
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") == "ResourceNotFoundException":
                continue
            raise ControlError("Could not verify the original AWS scheduler state") from None
        if result.get("State") != "DISABLED":
            raise ControlError("Original AWS schedules must be disabled before NCP startup")


def unlock_database(ssm, settings, deadline, clock, sleep):
    if not re.fullmatch(r"mi-[0-9a-f]{17}", settings.relay_id):
        raise ControlError("Registered unlock relay is required")
    while clock() < deadline:
        nodes = ssm.describe_instance_information(Filters=[{"Key": "InstanceIds", "Values": [settings.relay_id]}]).get("InstanceInformationList", [])
        if len(nodes) == 1:
            node = nodes[0]
            if node.get("IPAddress") != "10.60.1.10" or node.get("IamRole") != settings.relay_role:
                raise ControlError("SSM relay identity mismatch")
            if node.get("PingStatus") == "Online":
                break
        sleep(5)
    else:
        raise ControlError("Unlock relay did not come online")
    if deadline - clock() < 30:
        raise ControlError("Insufficient time for DB unlock")
    command = ssm.send_command(InstanceIds=[settings.relay_id], DocumentName=settings.unlock_document,
                               DocumentVersion="$DEFAULT", TimeoutSeconds=60,
                               CloudWatchOutputConfig={"CloudWatchOutputEnabled": False},
                               Comment="Scheduled encrypted MySQL volume unlock")["Command"]["CommandId"]
    while clock() < deadline:
        try:
            result = ssm.get_command_invocation(CommandId=command, InstanceId=settings.relay_id)
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") == "InvocationDoesNotExist":
                sleep(3)
                continue
            raise ControlError("Could not observe DB unlock command") from None
        status = result.get("Status")
        if status == "Success":
            return
        if status not in {"Pending", "InProgress", "Delayed"}:
            # Never log command output: host exceptions could accidentally contain secrets.
            raise ControlError("DB unlock failed; application health will not be accepted")
        sleep(3)
    raise ControlError("Timed out waiting for DB unlock")


def control(event, context, settings, ssm, scheduler, sns, *, now=None, clock=time.monotonic,
            sleep=time.sleep, factory=NcpClient, check_health=health):
    now = now or datetime.now(timezone.utc)
    try:
        action = event.get("action")
        if action not in {"start", "stop"}:
            raise ControlError("Only start and stop are supported")
        try:
            scheduled = datetime.fromisoformat(event["scheduled_time"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ControlError("Scheduler must provide a concrete scheduled timestamp") from None
        if scheduled.tzinfo is None:
            raise ControlError("Scheduled time must include a timezone")
        age = (now - scheduled).total_seconds()
        if age > 300 or age < -60:
            raise ControlError("Stale or future scheduled event was rejected")
        if action == "start":
            hour = now.astimezone(ZoneInfo("Asia/Seoul")).hour
            if not (hour >= 12 or hour < 3):
                raise ControlError("NCP startup is outside the 12:00-03:00 KST operating window")
            require_legacy_disabled(scheduler, settings)
        credentials = json.loads(ssm.get_parameter(Name=settings.parameter, WithDecryption=True)["Parameter"]["Value"])
        client = factory(credentials)
        # Validate both IDs/names before changing either server.
        app, db = client.detail(settings.app_id), client.detail(settings.db_id)
        validate_server(app, settings.app_id, settings.project + "-app")
        validate_server(db, settings.db_id, settings.project + "-db")
        if action == "start" and (app.get("publicIp") != settings.public_ip or db.get("publicIp")):
            raise ControlError("App public IP or DB network exposure does not match the intended layout")
        remaining = context.get_remaining_time_in_millis() / 1000 - 30
        deadline = clock() + min(810, max(0, remaining))
        order = [(settings.app_id, "app"), (settings.db_id, "db")]
        for instance, role in order:
            ensure(client, instance, settings.project + "-" + role, "RUN" if action == "start" else "NSTOP", deadline, clock, sleep)
        if action == "start":
            unlock_database(ssm, settings, deadline, clock, sleep)
            while clock() < deadline:
                if check_health(settings):
                    break
                sleep(5)
            else:
                raise ControlError("NCP app did not become healthy after VM startup")
        return {"status": "started" if action == "start" else "stopped", "order": [role for _, role in order]}
    except Exception as error:
        # Error class only: third-party exceptions can include decrypted data or headers.
        frames = traceback.extract_tb(error.__traceback__)
        location = (os.path.basename(frames[-1].filename) + ":" + str(frames[-1].lineno)) if frames else "unknown"
        print(json.dumps({"event": "control_failed", "error_type": type(error).__name__, "location": location}))
        try:
            label = event.get("action") if event.get("action") in {"start", "stop"} else "invalid-action"
            sns.publish(TopicArn=settings.alert_topic, Subject="[Afternote] NCP scheduler failed",
                        Message=f"NCP {label} did not complete. Error type: {type(error).__name__}. Check VM state and Lambda Errors; no forced shutdown API was used.")
        except Exception:
            pass  # Lambda Errors alarm is the independent notification path.
        if isinstance(error, ControlError):
            raise
        raise ControlError("NCP control failed; private details suppressed") from None


def acquire_lock(client, table, owner, epoch=time.time):
    now = int(epoch())
    try:
        client.put_item(TableName=table, Item={"lock_id": {"S": "environment"},
            "owner": {"S": owner}, "expires_at": {"N": str(now + 900)}},
            ConditionExpression="attribute_not_exists(lock_id) OR expires_at < :now",
            ExpressionAttributeValues={":now": {"N": str(now)}})
    except Exception:
        raise ControlError("Environment control lease is busy or unavailable") from None


def release_lock(client, table, owner):
    try:
        client.delete_item(TableName=table, Key={"lock_id": {"S": "environment"}},
            ConditionExpression="#owner = :owner", ExpressionAttributeNames={"#owner": "owner"},
            ExpressionAttributeValues={":owner": {"S": owner}})
    except Exception:
        raise ControlError("Could not release the owned environment control lease") from None


def handler(event, context):
    if os.environ.get("CONTROL_ENABLED", "false") != "true":
        return {"status": "disabled"}
    import boto3
    from botocore.config import Config
    config = Config(connect_timeout=3, read_timeout=5, retries={"max_attempts": 2})
    settings = Settings.from_env()
    locks = boto3.client("dynamodb", config=config)
    table, owner = os.environ["CONTROL_LOCK_TABLE"], context.aws_request_id
    acquire_lock(locks, table, owner)
    try:
        result = control(event, context, settings, boto3.client("ssm", config=config),
                       boto3.client("scheduler", config=config), boto3.client("sns", config=config))
    finally:
        release_lock(locks, table, owner)
    print(json.dumps({"event": "control_completed", **result}))
    return result
