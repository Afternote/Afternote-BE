#!/usr/bin/env python3
"""One-time app registration: activation JSON on stdin, no persistent secret file."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

if __name__ == '__main__':
    try:
        if os.geteuid() != 0 or Path('/etc/afternote/role').read_text().strip() != 'app':
            raise ValueError('App root only')
        if Path('/var/lib/amazon/ssm/registration').exists():
            raise ValueError('Already registered; do not replace node identity')
        activation = json.loads(sys.stdin.buffer.read(4096))
        identity, code = activation['ActivationId'], activation['ActivationCode']
        if not re.fullmatch(r'[0-9a-f-]{36}', identity) or not re.fullmatch(r'[A-Za-z0-9+/=_-]{10,128}', code):
            raise ValueError('Invalid activation response')
        env = os.environ.copy()
        env.update(AWS_SHARED_CREDENTIALS_FILE='/var/lib/afternote-ssm/credentials',
                   AWS_CONFIG_FILE='/etc/afternote/ssm-aws-config')
        for name in ['AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'AWS_PROFILE']:
            env.pop(name, None)
        service = 'snap.amazon-ssm-agent.amazon-ssm-agent.service'
        subprocess.run(['systemctl', 'stop', service], check=True, capture_output=True, timeout=60)
        subprocess.run(['/snap/amazon-ssm-agent/current/amazon-ssm-agent', '-register', '-code', code,
                        '-id', identity, '-region', 'ap-northeast-2'], env=env,
                       check=True, capture_output=True, timeout=60)
        subprocess.run(['systemctl', 'start', service], check=True, capture_output=True, timeout=60)
        print('App relay registered. Verify node identity in Systems Manager before scheduling.')
    except Exception as error:
        print('Relay registration failed (' + type(error).__name__ + '); activation details suppressed.', file=sys.stderr)
        sys.exit(1)
