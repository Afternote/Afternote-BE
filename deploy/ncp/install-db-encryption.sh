#!/usr/bin/env bash
# Prepare root helper + forced SSH account only. NEVER formats or unlocks a disk.
set -euo pipefail
umask 077
PUBKEY_FILE=${1:?Usage: sudo bash install-db-encryption.sh relay-public-key-file}
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
[[ $EUID -eq 0 && $(cat /etc/afternote/role) == db ]]
[[ -f $PUBKEY_FILE ]]
key=$(cat "$PUBKEY_FILE")
[[ $key =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ .*)?$ ]]
apt-get update
apt-get install -y cryptsetup e2fsprogs util-linux python3 sudo
install -m 0755 -o root -g root "$SCRIPT_DIR/db-volume.py" /usr/local/sbin/afternote-db-volume
if ! id cryptunlock >/dev/null 2>&1; then
  useradd --create-home --shell /bin/sh cryptunlock
fi
install -d -m 0755 -o root -g root /home/cryptunlock/.ssh
printf 'restrict,from="10.60.1.10",command="sudo -n /usr/local/sbin/afternote-db-volume unlock" %s\n' "$key" > /home/cryptunlock/.ssh/authorized_keys
chown root:root /home/cryptunlock /home/cryptunlock/.ssh/authorized_keys
chmod 0755 /home/cryptunlock
chmod 0644 /home/cryptunlock/.ssh/authorized_keys
printf 'cryptunlock ALL=(root) NOPASSWD: /usr/local/sbin/afternote-db-volume unlock\n' > /etc/sudoers.d/afternote-cryptunlock
chmod 0440 /etc/sudoers.d/afternote-cryptunlock
visudo -cf /etc/sudoers.d/afternote-cryptunlock
printf 'Helper installed. No disk formatted. Initialize the verified blank data device separately.\n'
