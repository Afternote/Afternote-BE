#!/usr/bin/env python3
"""Root-only LUKS2 bootstrap/unlock. Key is stdin only, never argv/file/log.

initialize DEVICE CONFIRM_DEVICE: explicitly format a blank 20GB disk ONCE.
unlock: open/mount the previously recorded UUID and start guarded MySQL.
check: refuse startup unless that exact LUKS device is mounted (no fallback).
"""
import fcntl
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys

CONFIG = Path('/etc/afternote/mysql-luks.json')
MOUNT = '/home/deploy/mysql'
MAPPER = 'afternote-mysql'


def run(args, *, data=None, capture=False, check=True):
    return subprocess.run(args, input=data, stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, check=check, timeout=180)


def output(args):
    return run(args, capture=True).stdout.decode().strip()


def key_from_stdin(stream):
    value = stream.read(66).strip()
    if not re.fullmatch(b'[0-9a-f]{64}', value):
        raise ValueError('Expected a 256-bit hexadecimal key on stdin')
    return value


def require_no_swap():
    if output(['swapon', '--show', '--noheadings']):
        raise ValueError('Disable unencrypted host swap before handling DB keys')


def mounted_source():
    result = run(['findmnt', '--mountpoint', MOUNT, '-n', '-o', 'SOURCE'], capture=True, check=False)
    if result.returncode not in (0, 1):
        raise ValueError('Could not inspect mount state')
    return result.stdout.decode().strip()


def load_config():
    if CONFIG.is_symlink() or CONFIG.stat().st_uid != 0 or CONFIG.stat().st_mode & 0o077:
        raise ValueError('Volume config must be root-owned and private')
    c = json.loads(CONFIG.read_text())
    if not re.fullmatch(r'[0-9a-f-]{36}', c['luks_uuid']) or c['mount'] != MOUNT or c['mapper'] != MAPPER:
        raise ValueError('Invalid fixed volume configuration')
    return c


def verify_mapper(c):
    detail = output(['cryptsetup', 'status', MAPPER])
    match = re.search(r'^\s*device:\s*(\S+)', detail, re.MULTILINE)
    if not match or output(['cryptsetup', 'luksUUID', match[1]]) != c['luks_uuid']:
        raise ValueError('Mapper is not the approved encrypted volume')
    return '/dev/mapper/' + MAPPER


def check(c):
    source = mounted_source()
    if not source or os.path.realpath(source) != os.path.realpath(verify_mapper(c)):
        raise ValueError('Encrypted MySQL mount is missing or incorrect')


def unlock(c, key):
    device = '/dev/disk/by-uuid/' + c['luks_uuid']
    if not Path(device).exists():
        raise ValueError('Expected LUKS UUID not attached')
    if not Path('/dev/mapper/' + MAPPER).exists():
        run(['cryptsetup', 'open', '--type', 'luks2', '--key-file', '-', device, MAPPER], data=key)
    mapper = verify_mapper(c)
    if not mounted_source():
        # Never format here. A missing filesystem is an error, not permission to erase.
        if output(['blkid', '-s', 'TYPE', '-o', 'value', mapper]) != 'ext4':
            raise ValueError('Expected initialized ext4 filesystem')
        if Path(MOUNT).is_symlink() or (Path(MOUNT).exists() and any(Path(MOUNT).iterdir())):
            raise ValueError('Mount path must be an empty directory, never existing plaintext data')
        Path(MOUNT).mkdir(parents=True, exist_ok=True)
        run(['mount', '-o', 'nodev,nosuid', mapper, MOUNT])
    check(c)


def initialize(device, confirm, key):
    if device != confirm or not device.startswith('/dev/disk/by-id/'):
        raise ValueError('Confirm the exact stable /dev/disk/by-id device twice')
    if CONFIG.exists() or Path('/dev/mapper/' + MAPPER).exists() or mounted_source():
        raise ValueError('Already configured; initialization is never repeated')
    if Path(MOUNT).is_symlink() or (Path(MOUNT).exists() and any(Path(MOUNT).iterdir())):
        raise ValueError('Existing plaintext data must be migrated separately')
    disk = json.loads(output(['lsblk', '--json', '--bytes', '--output', 'TYPE,SIZE,MOUNTPOINTS', device]))['blockdevices']
    if len(disk) != 1 or disk[0]['type'] != 'disk' or disk[0].get('children') or any(disk[0].get('mountpoints', [])):
        raise ValueError('Only an unused whole disk is allowed')
    if not 20_000_000_000 <= int(disk[0]['size']) <= 22_000_000_000:
        raise ValueError('Expected the explicitly approved 20GB data disk')
    if json.loads(output(['wipefs', '--json', device]))['signatures']:
        raise ValueError('Disk contains signatures; refusing overwrite')
    run(['cryptsetup', 'luksFormat', '--type', 'luks2', '--batch-mode', '--key-file', '-', device], data=key)
    uuid = output(['cryptsetup', 'luksUUID', device])
    run(['cryptsetup', 'open', '--type', 'luks2', '--key-file', '-', device, MAPPER], data=key)
    run(['mkfs.ext4', '/dev/mapper/' + MAPPER])
    CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with CONFIG.open('x') as file:
        os.chmod(CONFIG, 0o600)
        json.dump({'luks_uuid': uuid, 'mapper': MAPPER, 'mount': MOUNT}, file)
    unlock(load_config(), key)


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if os.geteuid() != 0:
        raise ValueError('Root is required')
    os.umask(0o077)
    with open('/run/afternote-db-volume.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        action = sys.argv[1:]
        if action == ['check']:
            check(load_config())
            return
        require_no_swap()
        key = key_from_stdin(sys.stdin.buffer)
        if len(action) == 3 and action[0] == 'initialize':
            initialize(action[1], action[2], key)
        elif action == ['unlock']:
            unlock(load_config(), key)
            # Do not wait while holding the volume lock: MySQL ExecStartPre calls check.
            run(['systemctl', 'start', '--no-block', 'afternote-mysql.service'])
        else:
            raise ValueError('Unsupported volume action')
    print('Encrypted DB volume ready.')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Encrypted DB volume operation failed (' + type(error).__name__ + '); no fallback.', file=sys.stderr)
        sys.exit(1)
