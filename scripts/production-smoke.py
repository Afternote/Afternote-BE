"""Production smoke against the designated contract account, with owned-data cleanup.

No mail, push, receiver invitations, account deletion, or bulk deletion is sent.
Only IDs returned by this run are eligible for deletion. Bodies/tokens stay private.
"""
import importlib.util
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

spec = importlib.util.spec_from_file_location("contract_login", Path(__file__).with_name("contract-login.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def main():
    base = os.environ["BASE_URL"].rstrip("/")
    token = module.login()
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print("::add-mask::" + token, flush=True)
    created = []
    failures = []
    count = 0
    marker = "migration-smoke-" + uuid.uuid4().hex[:12]
    category_marker = uuid.uuid4().hex[:8]

    def request(method, path, body=None, *, authenticated=True, allowed=None):
        nonlocal count
        headers = {"Content-Type": "application/json"}
        if authenticated:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(base + path, method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read()
        count += 1
        valid = status in allowed if allowed is not None else 200 <= status < 300
        # Never print response bodies (personal data, presigned credentials, tokens).
        print(f"{'PASS' if valid else 'FAIL'} {method} {path.split('?')[0]} HTTP {status}", flush=True)
        if not valid:
            raise RuntimeError(f"{method} {path.split('?')[0]} HTTP {status}")
        payload = json.loads(raw) if raw else {}
        return payload.get("data", payload)

    def owned_create(path, body, id_key, delete_path=None, delete_body=None):
        data = request("POST", path, body)
        ident = data.get(id_key)
        if not isinstance(ident, int) or ident < 1:
            raise RuntimeError("Create response missing owned resource ID")
        target = delete_path.format(id=ident) if delete_path else path + "/" + str(ident)
        cleanup_body = {delete_body: [ident]} if delete_body else None
        created.append((target, cleanup_body))
        return ident

    now = datetime.now(ZoneInfo("Asia/Seoul"))
    # These reads cover MySQL-backed user data, Redis-backed auth and app config.
    paths = ["/api/v1/users/me", "/api/v1/users/receivers", "/api/v1/users/push-settings",
             "/api/v1/users/marketing-consents", "/api/v1/users/connected-accounts",
             "/api/v1/users/passkeys", "/api/v1/users/notifications",
             "/api/v1/users/me/notification-preferences",
             "/api/v1/users/me/notification-preferences/anniversaries",
             "/api/v1/afternotes", "/api/v1/time-letters", "/api/v1/time-letters/temporary",
             "/api/v1/diary?yearMonth=" + now.strftime("%Y-%m"),
             "/api/v1/deep-thought", "/api/v1/deep-thought/categories",
             "/api/v1/daily-questions", "/api/v1/received-records",
             "/api/v1/app/version?platform=ANDROID&versionCode=1"]
    for path in paths:
        try:
            request("GET", path)
        except Exception as error:
            failures.append(str(error))
    for path in ["/api/v1/users/me", "/api/v1/afternotes", "/api/v1/time-letters"]:
        try:
            request("GET", path, authenticated=False, allowed={401, 403})
        except Exception as error:
            failures.append(str(error))

    try:
        try:
            request("POST", "/api/v1/deep-thought/categories", {"title": "x" * 11}, allowed={400})
        except Exception as error:
            failures.append(str(error))
        try:
            diary = owned_create("/api/v1/diary", {
                "title": marker, "content": "<p>Encrypted DB migration probe</p>",
                "isDraft": True, "todayMood": "SOSO"}, "diaryId")
            request("PATCH", f"/api/v1/diary/{diary}", {"title": marker + "-updated"})
            records = request("GET", "/api/v1/diary?draftOnly=true&yearMonth=" + now.strftime("%Y-%m"))
            if marker + "-updated" not in json.dumps(records):
                raise RuntimeError("Diary write/read roundtrip mismatch")
        except Exception as error:
            failures.append(str(error))
        try:
            category = owned_create("/api/v1/deep-thought/categories", {"title": category_marker}, "categoryId")
            thought = owned_create("/api/v1/deep-thought", {
                "title": marker, "content": "<p>Migration probe</p>", "isDraft": True,
                "category": category_marker, "tags": ["migration-smoke"]}, "deepThoughtId")
            request("PATCH", f"/api/v1/deep-thought/{thought}", {"title": marker + "-updated"})
            request("PATCH", f"/api/v1/deep-thought/categories/{category}", {"title": category_marker + "u"})
            thoughts = request("GET", "/api/v1/deep-thought?draftOnly=true")
            if marker + "-updated" not in json.dumps(thoughts):
                raise RuntimeError("Deep thought write/read roundtrip mismatch")
        except Exception as error:
            failures.append(str(error))
        try:
            synthetic_password = "synthetic-only-" + uuid.uuid4().hex
            note = owned_create("/api/v1/afternotes", {
                "category": "SOCIAL", "title": marker, "isDraft": True,
                "credentials": {"id": marker, "password": synthetic_password}}, "afternoteId")
            request("PATCH", f"/api/v1/afternotes/{note}", {"title": marker + "-updated"})
            detail = request("GET", f"/api/v1/afternotes/{note}")
            if marker not in json.dumps(detail) or (detail.get("credentials") or {}).get("password") != synthetic_password:
                raise RuntimeError("Afternote encryption write/read roundtrip mismatch")
        except Exception as error:
            failures.append(str(error))
        try:
            letter = owned_create("/api/v1/time-letters", {
                "title": marker, "status": "DRAFT", "deliveryMode": "DATE", "blocks": []},
                "id", delete_path="/api/v1/time-letters", delete_body="timeLetterIds")
            request("PATCH", f"/api/v1/time-letters/{letter}", {"title": marker + "-updated"})
            saved_letter = request("GET", f"/api/v1/time-letters/{letter}")
            if saved_letter.get("title") != marker + "-updated":
                raise RuntimeError("Time letter write/read roundtrip mismatch")
        except Exception as error:
            failures.append(str(error))
        try:
            signed = request("POST", "/api/v1/files/presigned-url", {
                "directory": "documents", "extension": "pdf", "contentLength": 32})
            if not signed.get("presignedUrl", "").startswith("https://") or not signed.get("fileKey"):
                raise RuntimeError("S3 presigned response missing fields")
        except Exception as error:
            failures.append(str(error))
    finally:
        for path, body in reversed(created):
            try:
                request("DELETE", path, body)
            except Exception:
                failures.append("Owned-data cleanup failed: " + path)
    print(f"Production smoke: {count} requests, {len(failures)} failures; owned-data cleanup attempted")
    for failure in failures:
        print("FAIL " + failure, file=sys.stderr)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
