"""Login without logging credentials or response bodies; stdout is token only."""
import json
import os
import sys
import urllib.error
import urllib.request


def login():
    body = json.dumps({"email": os.environ["CONTRACT_TEST_EMAIL"],
                       "password": os.environ["CONTRACT_TEST_PASSWORD"]}).encode()
    request = urllib.request.Request(
        os.environ["BASE_URL"].rstrip("/") + "/api/v1/auth/login", data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            token = (json.load(response).get("data") or {}).get("accessToken")
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"Contract login failed (HTTP {error.code})") from None
    if not isinstance(token, str) or not token:
        raise RuntimeError("Contract login response missing access token")
    return token


if __name__ == "__main__":
    try:
        print(login())
    except Exception as error:
        # Network error messages / HTTP bodies can contain private details.
        print(str(error) if isinstance(error, RuntimeError) else "Contract login failed", file=sys.stderr)
        sys.exit(22)
