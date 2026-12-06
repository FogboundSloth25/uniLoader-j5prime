#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actions-only explicit-DTB legacy kexec into Nura kernel and nested ext4 root."""
from pathlib import Path
import argparse
import importlib.util
import json
import os
import re
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]

def run(args, **kw):
    return subprocess.run(list(map(str, args)), check=True, **kw)

def main():
    assert os.environ.get('GITHUB_ACTIONS') == 'true', 'All QEMU belongs to Actions'
    p = argparse.ArgumentParser(); p.add_argument('--service', type=Path, required=True)
    p.add_argument('--target-image', type=Path, required=True); p.add_argument('--kexec', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True); a = p.parse_args()
    out = a.out.resolve(); out.mkdir(parents=True, exist_ok=True)
    spec = importlib.util.spec_from_file_location('legacy_overlay', ROOT / 'scripts/ci/on5xelte-smp-verbose-qemu.py')
    overlay = importlib.util.module_from_spec(spec); spec.loader.exec_module(overlay)
    original = (a.service / 'kernel-input/original-initramfs.cpio.gz').read_bytes()
    first = b'''#!/bin/sh
set -eu
export PATH=/sbin:/bin:/usr/sbin:/usr/bin
mount -t devtmpfs devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs sysfs /sys
echo LEGACY_FIRST_UUID=$(cat /proc/sys/kernel/random/boot_id)
/ci-kexec -d -c -l /ci-target-Image --dtb=/ci-target.dtb --initrd=/ci-target-initramfs --append='console=ttyAMA0,115200 rdinit=/legacy-target maxcpus=4 clk_ignore_unused pd_ignore_unused panic=0'
echo LEGACY_EXPLICIT_DTB_LOADED
/ci-kexec -e
echo LEGACY_FAILED_KEXEC_RETURNED
'''
    target = b'''#!/bin/sh
set -eu
export PATH=/sbin:/bin:/usr/sbin:/usr/bin
mount -t devtmpfs devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs sysfs /sys
[ "$(tr -d '\\000' </proc/device-tree/chosen/validloader,dtb-proof)" = explicit-target-v1 ]
echo LEGACY_TARGET_DTB_PROOF=explicit-target-v1
echo LEGACY_SECOND_UUID=$(cat /proc/sys/kernel/random/boot_id)
echo LEGACY_SECOND_CPUS=$(cat /sys/devices/system/cpu/online)
mkdir -p /outer /newroot
mount -t ext4 /dev/vda /outer
losetup /dev/loop0 /outer/rootfs.img
mount -t ext4 /dev/loop0 /newroot
[ "$(cat /newroot/rootfs-proof)" = nura-loop-root ]
mount -o bind /outer/home /newroot/home
[ "$(cat /newroot/home/preserved)" = keep-home ]
mount --move /dev /newroot/dev
mount --move /proc /newroot/proc
mount --move /sys /newroot/sys
exec switch_root /newroot /init
'''
    target_rd = overlay.add_file(original, 'legacy-target', target)
    fixture = (a.service / 'service-qemu/fixture.dts').read_text()
    fixture = re.sub(r'bootargs = "[^"]*";', 'bootargs = "console=ttyAMA0,115200 rdinit=/legacy-source maxcpus=4 panic=0";', fixture)
    fixture = re.sub(r'\s*(?:kaslr-seed|rng-seed) = <[^;]*>;', '', fixture)
    (out / 'source.dts').write_text(fixture)
    (out / 'target.dts').write_text(fixture + '\n/ { chosen { validloader,dtb-proof = "explicit-target-v1"; }; };\n')
    for name in ['source', 'target']:
        run(['dtc', '-I', 'dts', '-O', 'dtb', '-o', out / (name + '.dtb'), out / (name + '.dts')])
    source_rd = original
    for name, data in [('legacy-source', first), ('ci-kexec', a.kexec.read_bytes()),
                       ('ci-target-Image', a.target_image.read_bytes()), ('ci-target.dtb', (out / 'target.dtb').read_bytes()),
                       ('ci-target-initramfs', target_rd)]:
        source_rd = overlay.add_file(source_rd, name, data)
    with tempfile.TemporaryDirectory(prefix='legacy-loop-qemu-') as tmp:
        tmp = Path(tmp); inner = tmp / 'inner'; inner.mkdir()
        process = subprocess.Popen(['gzip', '-dc', str(a.service / 'kernel-input/original-initramfs.cpio.gz')], stdout=subprocess.PIPE)
        try:
            run(['cpio', '-id', '--no-absolute-filenames', 'bin*', 'sbin*', 'lib*', 'usr*', 'etc*'], cwd=inner, stdin=process.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        finally:
            process.stdout.close()
        assert process.wait() == 0
        (inner / 'init').unlink(missing_ok=True)
        (inner / 'init').write_text('#!/bin/sh\necho LEGACY_LOOP_SWITCH_ROOT_READY\nwhile :; do sleep 60; done\n')
        (inner / 'init').chmod(0o755); (inner / 'rootfs-proof').write_text('nura-loop-root\n')
        for name in ['home', 'dev', 'proc', 'sys']:
            (inner / name).mkdir(exist_ok=True)
        outer = tmp / 'outer'; outer.mkdir(); (outer / 'home').mkdir()
        (outer / 'home/preserved').write_text('keep-home\n')
        image = outer / 'rootfs.img'
        with image.open('wb') as f:
            f.truncate(64 << 20)
        run(['mkfs.ext4', '-q', '-F', '-d', inner, image])
        disk = tmp / 'outer.ext4'
        with disk.open('wb') as f:
            f.truncate(160 << 20)
        run(['mkfs.ext4', '-q', '-F', '-d', outer, disk])
        rd = tmp / 'source-initramfs'; rd.write_bytes(source_rd)
        command = ['qemu-system-aarch64', '-machine', 'virt,gic-version=2', '-cpu', 'cortex-a53',
                   '-smp', '4', '-m', '2048M', '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
                   '-nic', 'none', '-no-reboot', '-kernel', str(a.service / 'kernel-input/Image'),
                   '-initrd', str(rd), '-dtb', str(out / 'source.dtb'),
                   '-drive', 'if=none,id=loopdisk,format=raw,file=' + str(disk), '-device', 'virtio-blk-device,drive=loopdisk']
        with (out / 'console.txt').open('wb') as log:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 240
                while time.monotonic() < deadline:
                    text = (out / 'console.txt').read_text(errors='replace')
                    if any(s in text for s in ['Kernel panic', 'LEGACY_FAILED_KEXEC_RETURNED', 'BUG:']):
                        raise AssertionError(text[-6000:])
                    if 'LEGACY_LOOP_SWITCH_ROOT_READY' in text:
                        break
                    assert proc.poll() is None, text[-6000:]
                    time.sleep(.2)
                else:
                    raise AssertionError('Legacy target/loop-root marker timeout: ' + text[-6000:])
                one = re.search(r'LEGACY_FIRST_UUID=([^\s]+)', text)
                two = re.search(r'LEGACY_SECOND_UUID=([^\s]+)', text)
                assert one and two and one[1] != two[1]
                assert 'LEGACY_TARGET_DTB_PROOF=explicit-target-v1' in text and 'LEGACY_SECOND_CPUS=0-3' in text
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill(); proc.wait()
    (out / 'result.json').write_text(json.dumps({'result': 'PASS', 'API': 'legacy kexec_load forced with -c',
        'explicit_target_DTB': 'distinct marker observed in second kernel', 'second_kernel': 'actual Nura target Image',
        'loop_root': 'outer ext4 -> image-file ext4 -> persistent home bind -> switch_root',
        'CPU': 'Cortex-A53, four CPUs', 'hardware': 'not tested', 'Nura_Phosh_userspace': 'not exercised by this minimal root fixture'}, indent=2) + '\n')

if __name__ == '__main__':
    main()
