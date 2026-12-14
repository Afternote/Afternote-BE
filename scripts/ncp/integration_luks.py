#!/usr/bin/env python3
"""LUKS2 key check on a disposable container regular file. No host block devices.

Does not mount/open a mapper or use --privileged. This is not an NCP boot test.
"""
import subprocess

SCRIPT = r'''
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq cryptsetup-bin >/dev/null
truncate -s 64M /tmp/test-luks.img
printf '%064d' 1 | cryptsetup luksFormat --type luks2 --batch-mode --pbkdf argon2id --pbkdf-memory 65536 --iter-time 200 --key-file - /tmp/test-luks.img
cryptsetup isLuks --type luks2 /tmp/test-luks.img
printf '%064d' 1 | cryptsetup open --test-passphrase --key-file - /tmp/test-luks.img
if printf '%064d' 2 | cryptsetup open --test-passphrase --key-file - /tmp/test-luks.img; then
  echo 'Wrong key was accepted' >&2
  exit 1
fi
'''
if __name__ == '__main__':
    result = subprocess.run(['docker', 'run', '--rm', '-i', 'ubuntu:24.04', 'bash', '-se'],
                            input=SCRIPT, text=True, capture_output=True, timeout=300)
    if result.returncode:
        raise SystemExit('Disposable LUKS2 regular-file test failed: ' + result.stderr[-1500:])
    print('LUKS2 header, correct-key acceptance and wrong-key rejection passed; no host device/mapper used.')
