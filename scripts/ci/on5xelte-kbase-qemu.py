#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actual candidate Image/module on virt; intentionally no emulated Mali."""
import argparse
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[2]


def run(args, **kw):
    return subprocess.run(list(map(str, args)), check=True, **kw)


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('QEMU and compilation run only in GitHub Actions')
    parser = argparse.ArgumentParser()
    parser.add_argument('--phone-run', required=True)
    args = parser.parse_args()
    if not args.phone_run.isdigit():
        raise SystemExit('Expected numeric Actions run ID')
    out = ROOT / 'dist/kbase-qemu'
    build = ROOT / 'artifacts/kbase-qemu'
    out.mkdir(parents=True)
    build.mkdir(parents=True)
    repo = os.environ['GITHUB_REPOSITORY']
    meta = json.loads(subprocess.check_output(['gh', 'api', f'repos/{repo}/actions/runs/{args.phone_run}']))
    if meta['conclusion'] != 'success' or meta['path'].split('@')[0] != '.github/workflows/on5xelte-kbase.yml':
        raise SystemExit('Full kernel prerequisite not successful')
    source = meta['head_sha']
    run(['git', 'fetch', '--depth=1', 'origin', source])
    run(['git', 'diff', '--exit-code', source, 'HEAD', '--',
         'experiments/on5xelte-service/kbase/linux74.patch',
         'experiments/on5xelte-service/kbase/mm-export.patch',
         'experiments/on5xelte-service/kbase/config.fragment',
         'scripts/ci/on5xelte-kbase-build.py'])
    artifacts = json.loads(subprocess.check_output(
        ['gh', 'api', f'repos/{repo}/actions/runs/{args.phone_run}/artifacts']))['artifacts']
    selected = [a for a in artifacts if a['name'] == 'on5xelte-kbase-phone-kernel-' + source and not a['expired']]
    if len(selected) != 1:
        raise SystemExit('Expected exact full-kernel artifact')
    artifact = selected[0]
    archive = build / 'kernel.zip'
    with archive.open('wb') as stream:
        run(['gh', 'api', f'repos/{repo}/actions/artifacts/{artifact["id"]}/zip'], stdout=stream)
    if (archive.stat().st_size != artifact['size_in_bytes'] or
            'sha256:' + hashlib.sha256(archive.read_bytes()).hexdigest() != artifact['digest']):
        raise SystemExit('Full-kernel artifact hash mismatch')
    payload = build / 'payload'
    payload.mkdir()
    with zipfile.ZipFile(archive) as z:
        if z.testzip() is not None:
            raise SystemExit('Corrupt full-kernel artifact')
        for name in z.namelist():
            if not (payload / name).resolve().is_relative_to(payload.resolve()):
                raise SystemExit('Invalid artifact path')
        z.extractall(payload)
    run(['sha256sum', '--check', 'SHA256SUMS'], cwd=payload)
    proof = json.loads((payload / 'result.json').read_text())
    if proof['source_commit'] != source or not proof['result'].startswith('PASS full Image'):
        raise SystemExit('Kernel result/provenance mismatch')
    modules = list((payload / 'kernel-root/lib/modules').glob('*/kernel/drivers/gpu/arm/midgard/mali_kbase.ko'))
    if len(modules) != 1 or hashlib.sha256(modules[0].read_bytes()).hexdigest() != proof['module_sha256']:
        raise SystemExit('Expected exact linked kernel module')
    service_meta = json.loads((payload / 'service-input.json').read_text())
    base = build / 'service'
    base.mkdir()
    run(['gh', 'run', 'download', str(service_meta['id']), '--repo', repo,
         '--name', 'on5xelte-service-' + service_meta['head_sha'], '--dir', base])
    run(['sha256sum', '--check', 'SHA256SUMS'], cwd=base)
    spec = importlib.util.spec_from_file_location('kbase_newc', ROOT / 'scripts/ci/on5xelte-usb-rootfs.py')
    newc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(newc)
    original = (base / 'kernel-input/original-initramfs.cpio.gz').read_bytes()
    raw, trailer, records = newc.records(original)
    native = build / 'native32'
    src = build / 'native32.c'
    src.write_text('#include <stdio.h>\nint main(void) { if(sizeof(void*)!=4)return 1; puts("KBASE_NATIVE32_PASS"); return 0; }\n')
    run(['arm-linux-gnueabihf-gcc', '-static', '-O2', '-Wall', '-Wextra', '-Werror', src, '-o', native])
    init = b'''#!/bin/sh
set -eu
export PATH=/bin:/sbin:/usr/bin:/usr/sbin
mount -t devtmpfs devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs sysfs /sys
exec >/dev/ttyAMA0 2>&1
echo KBASE_FIXTURE_BEGIN
uname -a
test ! -e /proc/sys/fs/binfmt_misc/qemu-arm
/native32
insmod /mali_kbase.ko
test -d /sys/module/mali_kbase
test -d /sys/bus/platform/drivers/mali
test ! -e /dev/mali0
echo KBASE_MODULE_LOAD_PASS_NO_GPU_MODEL
rmmod mali_kbase
test ! -e /sys/module/mali_kbase
echo KBASE_MODULE_UNLOAD_PASS
echo KBASE_FIXTURE_PASS
poweroff -f
'''
    output = bytearray()
    inode = max(x['fields'][0] for x in records.values()) + 1

    def item(name, data, mode):
        nonlocal inode
        fields = [inode, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name.encode()) + 1, 0]
        inode += 1
        value = b'070701' + b''.join(f'{v:08x}'.encode() for v in fields) + name.encode() + b'\0'
        value += bytes(-len(value) % 4)
        value += data
        return value + bytes(-len(value) % 4)

    for name, row in records.items():
        output += item('init', init, stat.S_IFREG | 0o755) if name == 'init' else row['raw']
    for name, data, mode in [('native32', native.read_bytes(), 0o755),
                             ('mali_kbase.ko', modules[0].read_bytes(), 0o600)]:
        if name in records:
            raise SystemExit('Fixture record collision')
        output += item(name, data, stat.S_IFREG | mode)
    output += raw[trailer:]
    ramfs = out / 'fixture.cpio.gz'
    ramfs.write_bytes(gzip.compress(output, mtime=0))
    _, _, check = newc.records(ramfs.read_bytes())
    if any(check[n]['raw'] != row['raw'] for n, row in records.items() if n != 'init'):
        raise SystemExit('Original initramfs record changed')
    command = ['qemu-system-aarch64', '-M', 'virt,gic-version=2', '-cpu', 'cortex-a53',
               '-smp', '4', '-m', '512M', '-nographic', '-no-reboot', '-nic', 'none',
               '-kernel', str(payload / 'Image'), '-initrd', str(ramfs),
               '-append', 'console=ttyAMA0 rdinit=/init panic=-1']
    (out / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
    completed = subprocess.run(command, capture_output=True, text=True, timeout=90)
    console = completed.stdout + completed.stderr
    (out / 'console.txt').write_text(console)
    for marker in ['KBASE_NATIVE32_PASS', 'KBASE_MODULE_LOAD_PASS_NO_GPU_MODEL',
                   'KBASE_MODULE_UNLOAD_PASS', 'KBASE_FIXTURE_PASS']:
        if marker not in console:
            raise SystemExit('Missing QEMU gate: ' + marker)
    if completed.returncode or any(x in console for x in ['Kernel panic', 'BUG:', 'WARNING:', 'Unknown symbol', 'disagrees about version']):
        raise SystemExit('Candidate kernel/module fixture failed')
    (out / 'result.json').write_text(json.dumps({
        'result': 'PASS actual target Image, native ARM32 and kbase module load/unload',
        'source_commit': source, 'artifact': artifact, 'kernel': proof,
        'fixture': 'QEMU virt Cortex-A53 four CPUs, original BusyBox initramfs with only test init and binaries added',
        'hardware': 'NO Mali model; no probe/job/MMIO/thermal/presentation qualification',
        'qemu': subprocess.check_output(['qemu-system-aarch64', '--version'], text=True)}, indent=2) + '\n')


if __name__ == '__main__':
    main()
