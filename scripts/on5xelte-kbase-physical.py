#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline assembly only: private stock closure stays outside CI/repository."""
import argparse
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess

ROOT = Path(__file__).resolve().parents[1]
sha = lambda data: hashlib.sha256(data).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ['kernel-dir', 'base-ramfs', 'closure', 'probe-dir', 'out']:
        p.add_argument('--' + name, type=Path, required=True)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=False)
    proof = json.loads((a.kernel_dir / 'result.json').read_text())
    assert proof['result'].startswith('PASS full Image'), 'Full link prerequisite failed'
    for line in (a.kernel_dir / 'SHA256SUMS').read_text().splitlines():
        expected, name = line.split('  ', 1)
        target = a.kernel_dir / name
        assert target.resolve().is_relative_to(a.kernel_dir.resolve())
        assert sha(target.read_bytes()) == expected, name
    modules = list((a.kernel_dir / 'kernel-root/lib/modules').glob('*/kernel/drivers/gpu/arm/midgard/mali_kbase.ko'))
    assert len(modules) == 1 and sha(modules[0].read_bytes()) == proof['module_sha256']
    probe = a.probe_dir / 'mali32-probe'
    probe_proof = json.loads((a.probe_dir / 'build.json').read_text())
    assert sha(probe.read_bytes()) == probe_proof['binary_sha256']
    assert sha((ROOT / 'experiments/on5xelte-service/mali32-probe.c').read_bytes()) == probe_proof['source_sha256']
    spec = importlib.util.spec_from_file_location('physical_newc', ROOT / 'scripts/ci/on5xelte-usb-rootfs.py')
    newc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(newc)
    original = a.base_ramfs.read_bytes()
    raw, trailer, records = newc.records(original)
    assert 'bin/busybox' in records and 'opt/validloader-pfm/usr/bin/python3' in records
    extra = {}

    def add(name, data, mode):
        assert name not in records and name not in extra, name
        for parent in reversed(Path(name).parents):
            if str(parent) != '.' and str(parent) not in records and str(parent) not in extra:
                extra[str(parent)] = (b'', stat.S_IFDIR | 0o755)
        extra[name] = (data, mode)

    runtime_files = json.loads((a.closure / 'runtime-files.json').read_text())
    for name, row in runtime_files.items():
        path = a.closure / 'rootfs' / name
        if 'symlink' in row:
            assert path.is_symlink() and os.readlink(path) == row['symlink'], name
            data, mode = row['symlink'].encode(), stat.S_IFLNK | 0o777
        else:
            data = path.read_bytes()
            assert len(data) == row['bytes'] and sha(data) == row['sha256'], name
            mode = stat.S_IFREG | (0o755 if name.startswith(('usr/bin/', 'system/bin/')) else 0o644)
        if name == 'usr/bin/mali32-probe':
            data = probe.read_bytes()
        add('opt/mali32/' + name, data, mode)
    for name in ['dev', 'proc', 'sys', 'tmp']:
        add('opt/mali32/' + name, b'', stat.S_IFDIR | (0o1777 if name == 'tmp' else 0o755))
    add('mali_kbase.ko', modules[0].read_bytes(), stat.S_IFREG | 0o600)
    collector = ROOT / 'experiments/on5xelte-service/kbase/physical-probe.py'
    add('opt/gpu-probe.py', collector.read_bytes(), stat.S_IFREG | 0o600)
    usb = (ROOT / 'experiments/on5xelte-service/validloader-usb-control').read_text()
    old = '/usr/lib/validloader-pfm/flash_server.py'
    assert usb.count(old) == 1
    usb = usb.replace(old, '/opt/gpu-probe.py')
    add('usr/sbin/gpu-probe-usb', usb.encode(), stat.S_IFREG | 0o700)
    init = b'''#!/bin/sh
set -eu
export PATH=/bin:/sbin:/usr/bin:/usr/sbin
umask 077
mount -t devtmpfs devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mkdir -p /run /tmp
mount -t tmpfs -o mode=0755 tmpfs /run
mount -t tmpfs -o mode=1777 tmpfs /tmp
mkdir -p /run/validloader
exec </dev/null >/run/validloader/init.log 2>&1
hostname validloader-gpu-probe
echo PHYSICAL_GPU_PROBE_BEGIN
uname -a
for node in /dev/mmcblk0 /dev/mmcblk0p*; do
    [ ! -b "$node" ] || blockdev --setro "$node"
done
# Bound the diagnostic session; no automatic retry or GPU stress loop.
(sleep 600; /usr/sbin/validloader-reboot normal) &
(/usr/sbin/gpu-probe-usb || {
    echo GPU_PROBE_USB_FAILED
    cat /run/validloader/init.log >/dev/tty0 2>/dev/null || :
}) &
while :; do wait || :; sleep 1; done
'''
    inode = max(r['fields'][0] for r in records.values()) + 1

    def item(name, data, mode):
        nonlocal inode
        fields = [inode, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name.encode()) + 1, 0]
        inode += 1
        value = b'070701' + b''.join(f'{v:08x}'.encode() for v in fields) + name.encode() + b'\0'
        value += bytes(-len(value) % 4)
        value += data
        return value + bytes(-len(value) % 4)

    output = bytearray()
    for name, row in records.items():
        output += item(name, init, stat.S_IFREG | 0o755) if name in ('init', 'service-init') else row['raw']
    for name, (data, mode) in extra.items():
        output += item(name, data, mode)
    output += raw[trailer:]
    ramfs = gzip.compress(output, compresslevel=1, mtime=0)
    _, _, check = newc.records(ramfs)
    assert all(check[n]['raw'] == row['raw'] for n, row in records.items() if n not in ('init', 'service-init'))
    (a.out / 'initramfs').write_bytes(ramfs)
    for name in ['Image', 'on5xelte.dtb']:
        (a.out / name).write_bytes((a.kernel_dir / name).read_bytes())
    subprocess.run(['fdtput', '-t', 's', str(a.out / 'on5xelte.dtb'), '/chosen', 'bootargs',
                    'console=null rdinit=/init maxcpus=4 loglevel=7 clk_ignore_unused pd_ignore_unused panic=0'], check=True)
    report = {'kernel': proof, 'base_ramfs_sha256': sha(original),
              'probe': probe_proof, 'collector_sha256': sha(collector.read_bytes()),
              'components': {n: sha((a.out / n).read_bytes()) for n in ['Image', 'initramfs', 'on5xelte.dtb']},
              'original_records_preserved_except_init': len(records) - sum(n in records for n in ('init', 'service-init')),
              'scope': 'RAM-only hardware diagnostic; no rootfs mount or raw storage write',
              'envelope': 'ABI monitor context first; one host-requested 64x64 pbuffer and one compute dispatch, 10 seconds maximum; initial temperature <60 C; kernel TMU cutoff 76 C; no clock/voltage changes',
              'phone_execution': 'NOT RUN'}
    (a.out / 'physical-inputs.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'initramfs_bytes': len(ramfs), **report['components']}))


if __name__ == '__main__':
    main()
