#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""BOOT-only updater over an already qualified, strict USB SSH connection.

Inspect is the default. No eMMC node or missing qualification means no write.
Full BOOT backup remains on the host. Never retries an uncertain write and
never reboots automatically; a separately qualified reboot route must do that.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import uuid

PARTITION_BYTES = 65536 * 512
PARTITION_START = 124928

PROBE = r'''set -eu
printf 'KERNEL='; uname -r
printf 'BOOT_ID='; cat /proc/sys/kernel/random/boot_id
notes=$(sha256sum /sys/kernel/notes)
printf 'KERNEL_NOTES_SHA256=%s\n' "${notes%% *}"
printf 'BOARD='; tr '\000' ',' </sys/firmware/devicetree/base/compatible; echo
test -d /sys/class/block || { echo 'STORAGE=absent'; exit 0; }
found=0
for p in /sys/class/block/mmcblk*p*; do
    test -f "$p/uevent" || continue
    grep -qx 'PARTNAME=BOOT' "$p/uevent" || continue
    found=$((found+1))
    printf 'NODE='; basename "$p"
    printf 'START='; cat "$p/start"
    printf 'SECTORS='; cat "$p/size"
    printf 'DEV='; cat "$p/dev"
    printf 'PARENT='; readlink -f "$p"
done
printf 'MATCHES=%s\n' "$found"
'''


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate_probe(raw):
    rows = {}
    for line in raw.decode('ascii').splitlines():
        key, sep, value = line.partition('=')
        if not sep or key in rows:
            raise ValueError('Malformed or ambiguous device response')
        rows[key] = value
    if 'on5xelte-usbssh' not in rows.get('KERNEL', ''):
        raise ValueError('Not the selected mainline on5xelte kernel')
    if rows.get('BOARD', '').split(',')[:2] != ['samsung', 'on5xelte']:
        # DT compatible strings themselves contain commas.
        raise ValueError('Unexpected board')
    if 'samsung,exynos7570,' not in rows['BOARD']:
        raise ValueError('Unexpected SoC')
    if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', rows.get('BOOT_ID', '')):
        raise ValueError('Missing boot identity')
    if not re.fullmatch(r'[0-9a-f]{64}', rows.get('KERNEL_NOTES_SHA256', '')):
        raise ValueError('Missing exact running kernel notes identity')
    if rows.get('STORAGE') == 'absent' or rows.get('MATCHES') != '1':
        raise ValueError('eMMC/unique named BOOT is unavailable; storage bring-up required')
    if not re.fullmatch(r'mmcblk[0-9]+p[0-9]+', rows.get('NODE', '')):
        raise ValueError('Refusing a non-eMMC partition')
    if int(rows['START']) != PARTITION_START or int(rows['SECTORS']) * 512 != PARTITION_BYTES:
        raise ValueError('BOOT geometry differs from qualified PIT')
    if not re.fullmatch(r'[0-9]+:[0-9]+', rows.get('DEV', '')):
        raise ValueError('Missing device number')
    if '13540000.' not in rows.get('PARENT', ''):
        raise ValueError('Partition is not on the selected Exynos eMMC controller')
    return rows


def verify_backup(data, current):
    if len(data) != PARTITION_BYTES:
        raise ValueError('Short BOOT backup')
    if not current or len(current) > PARTITION_BYTES or data[:len(current)] != current:
        raise ValueError('Current BOOT differs from selected rollback image')


def verify_readback(data, candidate, backup):
    if len(data) != PARTITION_BYTES:
        raise ValueError('Short readback; write outcome is uncertain')
    if data[:len(candidate)] != candidate:
        raise ValueError('Candidate readback mismatch; do not reboot or retry')
    if data[len(candidate):] != backup[len(candidate):]:
        raise ValueError('Bytes outside candidate changed; do not reboot or retry')


def mount_guard(device_number, mountinfo='/proc/self/mountinfo'):
    if not re.fullmatch(r'[0-9]+:[0-9]+', device_number):
        raise ValueError('Invalid device number')
    return (f'if awk \'$3=="{device_number}" {{found=1}} END {{exit found}}\' '
            f'{shlex.quote(mountinfo)}; then :; else '
            'echo "BOOT is mounted or mountinfo cannot be read" >&2; exit 1; fi; ')


class Transport:
    def __init__(self, command):
        if not isinstance(command, list) or not command or command[0] != 'ssh':
            raise ValueError('Expected the qualified helper SSH_command array')
        required = ['StrictHostKeyChecking=yes', 'IdentitiesOnly=yes', 'IdentityAgent=none', 'BatchMode=yes']
        if any(item not in command for item in required):
            raise ValueError('Strict key-only SSH policy missing')
        if not command[-1].startswith('root@'):
            raise ValueError('Expected the qualified root control channel')
        self.command = command

    def run(self, script, data=None, timeout=60):
        r = subprocess.run(self.command + [script], input=data, capture_output=True, timeout=timeout)
        if r.returncode:
            raise RuntimeError('Remote operation failed: ' + r.stderr.decode(errors='replace')[-700:])
        return r.stdout


def package(image, verification):
    data = image.read_bytes()
    proof = json.loads(verification.read_text())
    if proof.get('target') != 'SM-G570F/on5xelte' or proof.get('write_scope') != ['BOOT']:
        raise ValueError('Candidate target/write scope is not BOOT-only on5xelte')
    if proof.get('BOOT_sha256') != digest(data) or proof.get('BOOT_bytes') != len(data):
        raise ValueError('Candidate verification/hash mismatch')
    if not (0 < len(data) < PARTITION_BYTES) or data[:8] != b'ANDROID!':
        raise ValueError('Invalid or oversized Android BOOT image')
    return data, proof


def update(transport, image, current, proof, qualification, state):
    state.mkdir(mode=0o700, parents=True, exist_ok=False)
    def save(name, value):
        (state / name).write_text(json.dumps(value, indent=2) + '\n')
    save('candidate.json', proof)
    live = validate_probe(transport.run(PROBE))
    save('before.json', live)
    # This receipt must come from the separately exercised, read-only eMMC
    # qualification, never from mere device enumeration or this updater.
    if (qualification.get('target') != 'SM-G570F/on5xelte'
            or qualification.get('storage_read_qualification') != 'PASS'
            or qualification.get('kernel_release') != live['KERNEL']
            or qualification.get('kernel_notes_sha256') != live['KERNEL_NOTES_SHA256']
            or qualification.get('BOOT_start_sectors') != PARTITION_START
            or qualification.get('BOOT_bytes') != PARTITION_BYTES
            or qualification.get('repeated_direct_and_buffered_reads') != 'PASS'):
        raise ValueError('Missing matching physical eMMC read qualification')
    node = '/dev/' + live['NODE']
    q = shlex.quote
    boot_id = q(live['BOOT_ID'])
    guard = (f'test "$(cat /proc/sys/kernel/random/boot_id)" = {boot_id}; '
             f'test -b {q(node)}; '
             f'test "$(cat /sys/class/block/{live["NODE"]}/dev)" = {q(live["DEV"])}; '
             + mount_guard(live['DEV']))
    # A known-size full read is required before any staging or write intent.
    backup = transport.run('set -eu; ' + guard + f'dd if={q(node)} bs=4096 count=8192 iflag=direct,fullblock status=none', timeout=90)
    verify_backup(backup, current)
    with (state / 'BOOT-before.img').open('xb') as f:
        f.write(backup); f.flush(); os.fsync(f.fileno())
    save('backup.json', {'bytes': len(backup), 'sha256': digest(backup)})
    if validate_probe(transport.run(PROBE)) != live:
        raise ValueError('Device identity changed during preparation')
    token = uuid.uuid4().hex
    stage = '/run/validloader/boot-update-' + token
    lock = '/run/validloader/boot-update.lock'
    transfer = ('set -eu; umask 077; ' + guard + f'mkdir {q(lock)}; mkdir {q(stage)}; cat >{q(stage + "/candidate.img")}; '
                f'test "$(wc -c <{q(stage + "/candidate.img")})" -eq {len(image)}; '
                f'test "$(sha256sum {q(stage + "/candidate.img")} | cut -d " " -f1)" = {q(digest(image))}')
    transport.run(transfer, data=image, timeout=90)
    save('staged.json', {'stage': stage, 'bytes': len(image), 'sha256': digest(image)})
    # Persist host intent before the one write. Any later exception preserves
    # the lock/receipt and returns UNCERTAIN, with no automatic replay/reboot.
    save('write-intent.json', {'node': node, 'write_scope': ['BOOT'], 'boot_id': live['BOOT_ID'], 'candidate_sha256': digest(image)})
    script = ('set -eu; ' + guard + f'test -d {q(lock)}; '
              f'test "$(sha256sum {q(stage + "/candidate.img")} | cut -d " " -f1)" = {q(digest(image))}; '
              f'printf "%s\\n" WRITING >{q(stage + "/receipt")}; '
              f'dd if={q(stage + "/candidate.img")} of={q(node)} bs=4096 conv=notrunc,fsync status=none; '
              f'blockdev --flushbufs {q(node)}; printf "%s\\n" WRITTEN >{q(stage + "/receipt")}')
    transport.run(script, timeout=90)
    after = transport.run('set -eu; ' + guard + f'dd if={q(node)} bs=4096 count=8192 iflag=direct,fullblock status=none', timeout=90)
    verify_readback(after, image, backup)
    save('result.json', {'result': 'PASS', 'BOOT_sha256': digest(image), 'full_partition_sha256': digest(after), 'outside_candidate_preserved': True, 'reboot_performed': False})
    transport.run('set -eu; ' + f'printf "%s\\n" VERIFIED >{q(stage + "/receipt")}; rmdir {q(lock)}')
    return {'result': 'PASS', 'write_scope': ['BOOT'], 'readback': 'PASS', 'reboot_performed': False}


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--connection', type=Path, required=True)
    p.add_argument('--apply', action='store_true')
    p.add_argument('--image', type=Path)
    p.add_argument('--verification', type=Path)
    p.add_argument('--current-image', type=Path)
    p.add_argument('--storage-qualification', type=Path)
    p.add_argument('--state-dir', type=Path)
    a = p.parse_args()
    t = Transport(json.loads(a.connection.read_text())['SSH_command'])
    if not a.apply:
        print(json.dumps({'result': 'DISCOVERED', **validate_probe(t.run(PROBE)), 'phone_write': False,
                          'physical_read_qualification': 'not established by inspect'}, indent=2))
        return
    if any(v is None for v in [a.image, a.verification, a.current_image, a.storage_qualification, a.state_dir]):
        p.error('--apply requires image, verification, current-image, storage-qualification and a new state-dir')
    image, proof = package(a.image, a.verification)
    print(json.dumps(update(t, image, a.current_image.read_bytes(), proof, json.loads(a.storage_qualification.read_text()), a.state_dir), indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('STOP: ' + str(error) + '; no automatic reboot/retry. Preserve any write-intent and recovery path.', file=sys.stderr)
        sys.exit(1)
