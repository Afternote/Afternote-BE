#!/usr/bin/env python3
"""SSM invokes this fixed root-only app-host relay; no keys in Run Command."""
import ipaddress
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys

CONFIG = Path('/etc/afternote/unlock-relay.json')


def relay(ssm, config, runner=subprocess.run):
    if config['db_host'] != '10.60.2.10' or not ipaddress.ip_address(config['db_host']).is_private:
        raise ValueError('Unexpected private DB target')
    if config['parameter'] != '/afternote/ncp/mysql/luks-key':
        raise ValueError('Unexpected key parameter')
    key = ssm.get_parameter(Name=config['parameter'], WithDecryption=True)['Parameter']['Value']
    if not re.fullmatch(r'[0-9a-f]{64}', key):
        raise ValueError('Invalid encryption key')
    # Forced DB-side command, root-only files, pinned SSH host key. No ProxyCommand.
    runner(['ssh', '-F', '/dev/null', '-T', '-i', '/etc/afternote/unlock-ssh-key',
            '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'UserKnownHostsFile=/etc/afternote/db-known-hosts', '-o', 'ConnectTimeout=10',
            'cryptunlock@' + config['db_host']], input=(key + '\n').encode(),
           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=240)


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if os.geteuid() != 0 or len(sys.argv) != 1:
        raise ValueError('Fixed root-only operation')
    if CONFIG.is_symlink() or CONFIG.stat().st_uid != 0 or CONFIG.stat().st_mode & 0o077:
        raise ValueError('Private root-owned relay config required')
    if subprocess.check_output(['swapon', '--show', '--noheadings']).strip():
        raise ValueError('Disable unencrypted app-host swap before handling the DB key')
    import boto3
    from botocore.config import Config
    os.environ['AWS_SHARED_CREDENTIALS_FILE'] = '/var/lib/afternote-ssm/credentials'
    os.environ['AWS_CONFIG_FILE'] = '/etc/afternote/ssm-aws-config'
    relay(boto3.Session(profile_name='default').client('ssm', region_name='ap-northeast-2',
                      config=Config(connect_timeout=5, read_timeout=10, retries={'max_attempts': 2})),
          json.loads(CONFIG.read_text()))
    print('DB unlock requested successfully.')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('DB unlock relay failed (' + type(error).__name__ + ').', file=sys.stderr)
        sys.exit(1)
