"""Deploy with OpenSSH, explicitly pinning the verified Ed25519 host key."""
import base64
import hashlib
import io
import os
from pathlib import Path
import re
import shlex
import subprocess
import tarfile
import tempfile


def main():
    host, user = os.environ["DEPLOY_HOST"], os.environ["DEPLOY_USER"]
    owner = os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
    if not re.fullmatch(r"[0-9]+-[0-9]+", owner):
        raise ValueError("Invalid deployment owner")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", host) or not re.fullmatch(r"[a-z_][a-z0-9_-]*", user):
        raise ValueError("Invalid SSH destination")
    with tempfile.TemporaryDirectory(prefix="afternote-ssh-") as directory:
        private = Path(directory) / "key"
        private.write_text(os.environ["DEPLOY_SSH_KEY"].rstrip() + "\n")
        private.chmod(0o600)
        scan = subprocess.run(["ssh-keyscan", "-T", "10", "-t", "ed25519", host],
                              capture_output=True, check=True, timeout=30)
        keys = [line.split() for line in scan.stdout.decode().splitlines() if line and not line.startswith("#")]
        if len(keys) != 1 or len(keys[0]) != 3 or keys[0][1] != "ssh-ed25519":
            raise ValueError("Expected one Ed25519 host key")
        fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(keys[0][2])).digest()).decode().rstrip("=")
        if fingerprint != os.environ["DEPLOY_HOST_FINGERPRINT"].strip():
            raise ValueError("SSH host key fingerprint mismatch")
        known = Path(directory) / "known_hosts"
        known.write_bytes(scan.stdout)
        common = ["ssh", "-F", "/dev/null", "-i", str(private), "-o", "IdentitiesOnly=yes",
                  "-o", "BatchMode=yes", "-o", "ForwardAgent=no", "-o", "StrictHostKeyChecking=yes",
                  "-o", "HostKeyAlgorithms=ssh-ed25519", "-o", "UserKnownHostsFile=" + str(known),
                  "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
                  user + "@" + host]
        remote = "/tmp/afternote-deploy-" + owner
        bundle = io.BytesIO()
        with tarfile.open(fileobj=bundle, mode="w") as archive:
            for name in ["nginx/nginx.conf", "docker-compose.yml", "scripts", "systemd", "production.env"]:
                archive.add(Path("deploy") / name, arcname=name, filter=lambda info: None if "__pycache__" in info.name else info)
        subprocess.run(common + ["umask 077; mkdir -p " + shlex.quote(remote) + "; tar -xf - -C " + shlex.quote(remote)],
                       input=bundle.getvalue(), check=True, timeout=120)
        command = shlex.join(["env", "CERTBOT_EMAIL=" + os.environ.get("CERTBOT_EMAIL", ""),
                              "TLS_RENEW_ENABLED=" + os.environ["TLS_RENEW_ENABLED"],
                              "bash", remote + "/scripts/deploy.sh", remote])
        subprocess.run(common + [command], check=True, timeout=1200)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Do not include subprocess argv/env in errors: they contain a private path/email.
        raise SystemExit("SSH deployment failed (" + type(error).__name__ + "). Check the preceding remote status.") from None
