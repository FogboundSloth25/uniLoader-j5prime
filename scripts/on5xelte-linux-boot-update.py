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
import time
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
    node=${p##*/}; printf 'NODE=%s\n' "$node"
    printf 'START='; cat "$p/start"
    printf 'SECTORS='; cat "$p/size"
    printf 'DEV='; cat "$p/dev"
    printf 'PARENT='; readlink -f "$p"
done
printf 'MATCHES=%s\n' "$found"
if [ "$found" -eq 1 ]; then
    card=${node%%p*}
    for n in life_time pre_eol_info; do
        case "$n" in life_time) printf 'CARD_LIFE_TIME=';; pre_eol_info) printf 'CARD_PRE_EOL=';; esac
        if test -r "/sys/class/block/$card/device/$n"; then cat "/sys/class/block/$card/device/$n"; else printf 'UNAVAILABLE\n'; fi
    done
fi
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
    return (f'if awk \'$3=="{device_number}" {{exit 1}}\' '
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


def identity_only(live):
    return {k: v for k, v in live.items() if k not in ['CARD_LIFE_TIME', 'CARD_PRE_EOL']}


def validate_write_health(live):
    life = live.get('CARD_LIFE_TIME', '').lower().split()
    allowed = {f'0x{x:02x}' for x in range(1, 11)}
    if len(life) != 2 or not all(x in allowed for x in life):
        raise ValueError('eMMC lifetime is unknown or beyond rated range; automatic BOOT write refused')
    if live.get('CARD_PRE_EOL', '').strip().lower() != '0x01':
        raise ValueError('eMMC pre-EOL is unknown, warning or urgent; automatic BOOT write refused')
    return {'life_time': life, 'pre_eol': '0x01'}


def write_health_guard(live):
    base = re.fullmatch(r'(mmcblk[0-9]+)p[0-9]+', live['NODE'])
    if not base:
        raise ValueError('Invalid eMMC partition')
    path = '/sys/class/block/' + base[1] + '/device'
    q = shlex.quote
    return (f'life=$(cat {q(path + "/life_time")}); set -f; set -- $life; test "$#" -eq 2; '
            'for wear in "$@"; do case "$wear" in '
            '0x01|0x02|0x03|0x04|0x05|0x06|0x07|0x08|0x09|0x0a) :;; '
            '*) echo "eMMC lifetime blocks automatic write" >&2; exit 1;; esac; done; '
            f'test "$(cat {q(path + "/pre_eol_info")})" = 0x01; ')


def device_guard(live):
    q = shlex.quote
    node = '/dev/' + live['NODE']
    return (f'test "$(cat /proc/sys/kernel/random/boot_id)" = {q(live["BOOT_ID"])}; '
            f'test -b {q(node)}; '
            f'test "$(cat /sys/class/block/{live["NODE"]}/dev)" = {q(live["DEV"])}; '
            f'test "$(cat /sys/class/block/{live["NODE"]}/start)" = {PARTITION_START}; '
            f'test "$(cat /sys/class/block/{live["NODE"]}/size)" = {PARTITION_BYTES // 512}; '
            + mount_guard(live['DEV']))


def durable_bytes(path, data):
    with path.open('xb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save_record(state, name, value):
    durable_bytes(state / name, (json.dumps(value, indent=2) + '\n').encode())


def worker_script(guard, stage, node, image, tail_hash, lock='/run/validloader/boot-update.lock', tool_path='/sbin:/bin:/usr/sbin:/usr/bin', write_guard=''):
    """The same write/readback body is exercised against regular-file fixtures.

    Production callers supply a validated eMMC node and device_guard. A mkdir
    claim makes even duplicate launch requests incapable of repeating a write.
    The lock remains until reboot, including after successful verification.
    """
    q = shlex.quote
    return f'''#!/bin/sh
set -eu
umask 077
export PATH={q(tool_path)}
cd {q(stage)}
mkdir worker.claim || exit 75
receipt() {{
    printf '%s\\n' "$1" >receipt.tmp
    mv receipt.tmp receipt
}}
failed() {{
    rc=$?
    trap - EXIT
    if [ "$rc" -ne 0 ]; then receipt "FAILED $rc"; fi
    exit "$rc"
}}
trap failed EXIT
{guard}
test -d {q(lock)}
test "$(cat {q(lock + "/owner")})" = {q(stage)}
test "$(wc -c <candidate.img)" -eq {len(image)}
test "$(sha256sum candidate.img | cut -d ' ' -f1)" = {q(digest(image))}
{write_guard}
receipt WRITING
dd if=candidate.img of={q(node)} bs=4096 conv=notrunc,fsync status=none
blockdev --flushbufs {q(node)}
receipt READING
dd if={q(node)} of=readback.img bs=4096 count=8192 iflag=direct,fullblock status=none
test "$(wc -c <readback.img)" -eq {PARTITION_BYTES}
head -c {len(image)} readback.img >readback-prefix.img
tail -c +{len(image) + 1} readback.img >readback-tail.img
test "$(wc -c <readback-prefix.img)" -eq {len(image)}
test "$(wc -c <readback-tail.img)" -eq {PARTITION_BYTES - len(image)}
test "$(sha256sum readback-prefix.img | cut -d ' ' -f1)" = {q(digest(image))}
test "$(sha256sum readback-tail.img | cut -d ' ' -f1)" = {q(tail_hash)}
{guard}
full=$(sha256sum readback.img)
receipt "VERIFIED ${{full%% *}}"
'''


def observe(transport, state):
    """Read-only remote recovery of a launched job; never launches or writes."""
    job = json.loads((state / 'job.json').read_text())
    stage = job['stage']
    if not re.fullmatch(r'/run/validloader/boot-update-[0-9a-f]{32}', stage):
        raise ValueError('Invalid saved stage')
    live = validate_probe(transport.run(PROBE))
    if identity_only(live) != identity_only(job['live']):
        raise ValueError('Boot/device identity changed; preserve recovery and inspect BOOT before proceeding')
    q = shlex.quote
    receipt = transport.run('set -eu; ' + device_guard(live)
                            + f'if test -f {q(stage + "/receipt")}; then cat {q(stage + "/receipt")}; '
                              'else printf "PENDING\\n"; fi;', timeout=8).decode('ascii').strip()
    if receipt in ['PENDING', 'WRITING', 'READING']:
        return {'result': 'PENDING', 'remote_status': receipt, 'write_repeated': False,
                'reboot_performed': False, 'observation_command': '--observe --state-dir ' + str(state)}
    if re.fullmatch(r'FAILED [0-9]+', receipt):
        raise ValueError('Remote worker failed (' + receipt + '); retain lock and recovery; never relaunch')
    if not re.fullmatch(r'VERIFIED [0-9a-f]{64}', receipt):
        raise ValueError('Unrecognized remote receipt; write outcome remains uncertain')
    image = (state / 'candidate.img').read_bytes()
    backup = (state / 'BOOT-before.img').read_bytes()
    if digest(image) != job['candidate_sha256'] or digest(backup) != job['backup_sha256']:
        raise ValueError('Saved candidate or backup changed')
    after = transport.run('set -eu; ' + device_guard(live)
                          + f'dd if={q("/dev/" + live["NODE"])} bs=4096 count=8192 iflag=direct,fullblock status=none', timeout=90)
    verify_readback(after, image, backup)
    if digest(after) != receipt.split()[1]:
        raise ValueError('Worker and independent host readback differ; do not reboot')
    result = {'result': 'PASS', 'BOOT_sha256': digest(image), 'full_partition_sha256': digest(after),
              'outside_candidate_preserved': True, 'write_scope': ['BOOT'], 'readback': 'PASS',
              'worker_receipt': receipt, 'write_repeated': False, 'reboot_performed': False,
              'remote_lock': 'retained until reboot; no second write in this boot'}
    if (state / 'result.json').exists():
        if json.loads((state / 'result.json').read_text()) != result:
            raise ValueError('Prior observed result differs')
    else:
        save_record(state, 'result.json', result)
    return result


def update(transport, image, current, proof, qualification, state, wait_seconds=90):
    state.mkdir(mode=0o700, parents=True, exist_ok=False)
    save_record(state, 'candidate.json', proof)
    live = validate_probe(transport.run(PROBE))
    save_record(state, 'before.json', live)
    save_record(state, 'write-health.json', validate_write_health(live))
    if (qualification.get('target') != 'SM-G570F/on5xelte'
            or qualification.get('storage_read_qualification') != 'PASS'
            or qualification.get('kernel_release') != live['KERNEL']
            or qualification.get('kernel_notes_sha256') != live['KERNEL_NOTES_SHA256']
            or qualification.get('BOOT_start_sectors') != PARTITION_START
            or qualification.get('BOOT_bytes') != PARTITION_BYTES
            or qualification.get('repeated_direct_and_buffered_reads') != 'PASS'):
        raise ValueError('Missing matching physical eMMC read qualification')
    q = shlex.quote
    guard = device_guard(live)
    node = '/dev/' + live['NODE']
    backup = transport.run('set -eu; ' + guard
                           + f'dd if={q(node)} bs=4096 count=8192 iflag=direct,fullblock status=none', timeout=90)
    verify_backup(backup, current)
    durable_bytes(state / 'BOOT-before.img', backup)
    save_record(state, 'backup.json', {'bytes': len(backup), 'sha256': digest(backup)})
    if image == current:
        result = {'result': 'NO_CHANGE', 'BOOT_sha256': digest(image), 'phone_write': False, 'reboot_performed': False}
        save_record(state, 'result.json', result)
        return result
    latest = validate_probe(transport.run(PROBE))
    if identity_only(latest) != identity_only(live):
        raise ValueError('Device identity changed during preparation')
    validate_write_health(latest)
    transport.run('set -eu; for n in nohup setsid sh dd blockdev sha256sum head tail awk mv; do command -v "$n" >/dev/null; done')
    stage = '/run/validloader/boot-update-' + uuid.uuid4().hex
    lock = '/run/validloader/boot-update.lock'
    worker = worker_script(guard, stage, node, image, digest(backup[len(image):]), write_guard=write_health_guard(live)).encode()
    durable_bytes(state / 'candidate.img', image)
    durable_bytes(state / 'worker.sh', worker)
    save_record(state, 'job.json', {'stage': stage, 'live': live, 'candidate_sha256': digest(image),
                                  'backup_sha256': digest(backup), 'worker_sha256': digest(worker)})
    transport.run('set -eu; umask 077; ' + guard + f'mkdir {q(lock)}; printf "%s\\n" {q(stage)} >{q(lock + "/owner")}; '
                  f'mkdir {q(stage)}; cat >{q(stage + "/candidate.img")}; '
                  f'test "$(wc -c <{q(stage + "/candidate.img")})" -eq {len(image)}; '
                  f'test "$(sha256sum {q(stage + "/candidate.img")} | cut -d " " -f1)" = {q(digest(image))}', data=image, timeout=90)
    transport.run('set -eu; umask 077; ' + guard + f'cat >{q(stage + "/worker.sh")}; '
                  f'test "$(sha256sum {q(stage + "/worker.sh")} | cut -d " " -f1)" = {q(digest(worker))}; '
                  f'chmod 700 {q(stage + "/worker.sh")}', data=worker, timeout=30)
    save_record(state, 'write-intent.json', {'node': node, 'stage': stage, 'write_scope': ['BOOT'],
                                          'boot_id': live['BOOT_ID'], 'candidate_sha256': digest(image),
                                          'resume_policy': 'observe only; never repeat launch or dd'})
    launch = ('set -eu; ' + guard
              + f'test "$(sha256sum {q(stage + "/worker.sh")} | cut -d " " -f1)" = {q(digest(worker))}; '
              + f'nohup setsid sh {q(stage + "/worker.sh")} </dev/null >{q(stage + "/worker.log")} 2>&1 &\n'
                'printf "LAUNCHED\\n"\n')
    try:
        ack = transport.run(launch, timeout=12)
        save_record(state, 'launch.json', {'reply': ack.decode(errors='replace'), 'launch_repeated': False})
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        save_record(state, 'launch-uncertain.json', {'error': str(error), 'launch_repeated': False})
    # Only read-only observations can repeat after channel loss. The worker
    # holds its own process/session, stdio, claim, write-once lock and receipt.
    end = time.monotonic() + wait_seconds
    last = {'result': 'PENDING', 'remote_status': 'UNOBSERVED', 'write_repeated': False, 'reboot_performed': False}
    while True:
        try:
            last = observe(transport, state)
            if last['result'] == 'PASS':
                return last
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            last = {'result': 'PENDING', 'remote_status': 'SSH_UNAVAILABLE', 'last_error': str(error),
                    'write_repeated': False, 'reboot_performed': False}
        if time.monotonic() >= end:
            save_record(state, 'pending.json', last)
            return last
        time.sleep(.5)


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--connection', type=Path, required=True)
    actions = p.add_mutually_exclusive_group()
    actions.add_argument('--apply', action='store_true')
    actions.add_argument('--observe', action='store_true', help='Read-only observation of one saved write intent')
    p.add_argument('--image', type=Path)
    p.add_argument('--verification', type=Path)
    p.add_argument('--current-image', type=Path)
    p.add_argument('--storage-qualification', type=Path)
    p.add_argument('--state-dir', type=Path)
    a = p.parse_args()
    t = Transport(json.loads(a.connection.read_text())['SSH_command'])
    if a.observe:
        if a.state_dir is None:
            p.error('--observe requires the existing --state-dir')
        result = observe(t, a.state_dir)
        print(json.dumps(result, indent=2))
        if result['result'] == 'PENDING':
            raise SystemExit(3)
        return
    if not a.apply:
        print(json.dumps({'result': 'DISCOVERED', **validate_probe(t.run(PROBE)), 'phone_write': False,
                          'physical_read_qualification': 'not established by inspect'}, indent=2))
        return
    if any(v is None for v in [a.image, a.verification, a.current_image, a.storage_qualification, a.state_dir]):
        p.error('--apply requires image, verification, current-image, storage-qualification and a new state-dir')
    image, proof = package(a.image, a.verification)
    result = update(t, image, a.current_image.read_bytes(), proof, json.loads(a.storage_qualification.read_text()), a.state_dir)
    print(json.dumps(result, indent=2))
    if result['result'] == 'PENDING':
        raise SystemExit(3)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('STOP: ' + str(error) + '; no automatic reboot/retry. Preserve any write-intent and recovery path.', file=sys.stderr)
        sys.exit(1)
