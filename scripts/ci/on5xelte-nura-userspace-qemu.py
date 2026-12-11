#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actions-only real Nura image -> production init -> systemd -> Phosh greeter."""
from pathlib import Path
from collections import Counter
import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
E = ROOT / 'experiments/on5xelte-service'

def run(args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)

def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts/ci' / filename)
    value = importlib.util.module_from_spec(spec); spec.loader.exec_module(value); return value

def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('All QEMU runs belong to GitHub Actions')
    p = argparse.ArgumentParser(); p.add_argument('--service', type=Path, required=True)
    p.add_argument('--payload', type=Path, required=True); a = p.parse_args()
    out = a.payload / 'userspace-qemu'; out.mkdir()
    identity = '1' * 64
    reporter = '''#!/bin/sh
exec >/dev/ttyAMA0 2>&1
echo NURA_SYSTEMD_REPORTER_READY
if [ -e /proc/sys/fs/binfmt_misc/qemu-arm ] || ! /usr/libexec/nura-ci-arm32; then
    echo NURA_FULL_UI_FAILED
    exit 1
fi
diagnostics() {
    python3 - <<'PYDIAG'
import json, runpy
state = runpy.run_path('/usr/libexec/validloader-state')
print(json.dumps(state['graphical_diagnostics'](), sort_keys=True))
PYDIAG
}
for n in $(seq 1 240); do
    if [ -s /.validloader-data/nura/state/boot-success.json ]; then
        cat /.validloader-data/nura/state/boot-success.json
        sleep 30
        diag="$(diagnostics)"
        printf 'NURA_GRAPHICS_DIAGNOSTICS %s\n' "$diag"
        if ! printf '%s' "$diag" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert d["ready"]; assert d["processes"].get("phoc"); assert d["processes"].get("phosh") or d["processes"].get("phrog"); assert d["drm_cards"]; assert d["wayland_sockets"]; assert 1 in d["compositor_shell_states"].values()'; then
            echo NURA_FULL_UI_FAILED
            journalctl -b -t phrog -t phoc -n 150 --no-pager
            journalctl -b _UID=109 -n 250 --no-pager
            ps -eo pid,comm,args
            while :; do sleep 60; done
        fi
        echo NURA_FULL_UI_READY
        journalctl -b -t phrog -t phoc -n 100 --no-pager
        journalctl -b _UID=109 -n 250 --no-pager
        ps -eo pid,comm,args
        runuser -u greetd -- env XDG_RUNTIME_DIR=/run/user/109 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/109/bus gdbus call --session --dest org.gnome.ScreenSaver --object-path /org/gnome/ScreenSaver --method org.gnome.ScreenSaver.GetActive
        runuser -u greetd -- env XDG_RUNTIME_DIR=/run/user/109 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/109/bus gsettings get org.gnome.desktop.session idle-delay
        cat /sys/class/drm/card*-*/status /sys/class/drm/card*-*/dpms
        if python3 -c 'import runpy; assert runpy.run_path("/usr/libexec/validloader-state")["graphical_ready"]()'; then
            echo NURA_GREETER_SETTLED
        else
            echo NURA_FULL_UI_FAILED
        fi
        while :; do sleep 60; done
    fi
    if [ "$((n % 5))" = 0 ]; then
        diag="$(diagnostics)"
        printf 'NURA_GRAPHICS_DIAGNOSTICS %s\n' "$diag"
        systemctl --no-pager --failed
        journalctl -b -u greetd.service -u nura-boot-success.service -u user@109.service -n 70 --no-pager
        journalctl -b -t phrog -t phoc -n 100 --no-pager
        systemctl show greetd.service nura-boot-success.service -p ActiveState -p SubState -p Result
    fi
    sleep 1
done
journalctl -b -n 160 --no-pager
journalctl -b -t phrog -t phoc --no-pager
systemctl --no-pager status greetd.service nura-boot-success.service
echo NURA_FULL_UI_FAILED
while :; do sleep 60; done
'''
    with tempfile.TemporaryDirectory(prefix='nura-userspace-') as tmp:
        tmp = Path(tmp); outer = tmp / 'outer'; root = outer / 'nura/system' / identity
        root.mkdir(parents=True); mount = tmp / 'mount'; mount.mkdir()
        fixture = root / 'rootfs.bin'
        run(['cp', '--reflink=auto', '--sparse=always', a.payload / 'rootfs.img', fixture])
        arm32_source = tmp / 'native-arm32.c'
        arm32_source.write_text('#include <stdio.h>\nint main(void) {\n'
                               'if (sizeof(void *) != 4) return 1;\n'
                               'puts("NURA_NATIVE_ARM32_PASS pointer_bits=32"); return 0; }\n')
        arm32_binary = tmp / 'native-arm32'
        run(['arm-linux-gnueabihf-gcc', '-static', '-O2', '-Wall', '-Wextra', '-Werror',
             arm32_source, '-o', arm32_binary])
        elf = arm32_binary.read_bytes()
        assert elf[:5] == b'\x7fELF\x01' and int.from_bytes(elf[18:20], 'little') == 40
        (out / 'arm32-binary.json').write_text(json.dumps({
            'sha256': hashlib.sha256(elf).hexdigest(), 'elf_class': 32, 'machine': 'ARM',
            'compiler': subprocess.check_output(['arm-linux-gnueabihf-gcc', '--version'], text=True),
            'execution': 'Inside actual target ARM64 kernel; no guest qemu-arm binfmt handler allowed'}, indent=2) + '\n')
        run(['sudo', 'mount', '-o', 'loop', fixture, mount])
        try:
            run(['sudo', 'install', '-Dm755', arm32_binary, mount / 'usr/libexec/nura-ci-arm32'])
            # Explicit fixture changes: serial observer, no physical input/USB,
            # and suppress only the failure reboot so its evidence can be read.
            files = {
                # QEMU virt has no Mali-T720 model. This substitution validates
                # userspace only and must never be written back to the payload.
                'usr/libexec/nura-render-environment': 'export G_MESSAGES_DEBUG=phoc-server\nexport GSK_RENDERER=cairo\nexport WLR_RENDERER=pixman\nexport WLR_RENDERER_ALLOW_SOFTWARE=1\nexport LIBGL_ALWAYS_SOFTWARE=1\n',
                'usr/libexec/nura-ci-report': reporter,
                'etc/systemd/system/nura-ci-report.service': '[Unit]\nAfter=basic.target\n[Service]\nExecStart=/usr/libexec/nura-ci-report\n',
                'etc/systemd/system/nura-boot-failure.service.d/ci.conf': '[Service]\nExecStart=\nExecStart=/bin/true\n',
            }
            # greetd sanitizes the greeter's environment. A service-level
            # Environment= does not reach phoc; set this fixture-only exception
            # inside the greeter session wrapper after that boundary.
            wrapper = 'usr/libexec/phrog-greetd-session'
            original_wrapper = subprocess.check_output(['sudo', 'cat', mount / wrapper], text=True)
            assert original_wrapper.startswith('#!/bin/bash\n')
            files[wrapper] = original_wrapper.replace('#!/bin/bash\n', '#!/bin/bash\nexport WLR_LIBINPUT_NO_DEVICES=1\n', 1)
            for name, data in files.items():
                src = tmp / ('file-' + str(len(list(tmp.glob('file-*'))))); src.write_text(data)
                run(['sudo', 'install', '-Dm755' if name in ['usr/libexec/nura-ci-report', wrapper] else '-Dm644', src, mount / name])
            run(['sudo', 'ln', '-s', '../nura-ci-report.service', mount / 'etc/systemd/system/multi-user.target.wants/nura-ci-report.service'])
            run(['sudo', 'ln', '-sf', '/dev/null', mount / 'etc/systemd/system/nura-usb.service'])
        finally:
            run(['sudo', 'umount', mount])
        for name in ['state', 'staging', 'data']:
            (outer / 'nura' / name).mkdir()
        (outer / 'nura/state/boot-attempt.json').write_text(json.dumps({'id': identity, 'pending': True}))
        disk = tmp / 'userdata.ext4'
        with disk.open('wb') as f:
            f.truncate(7 << 30)
        run(['mkfs.ext4', '-q', '-F', '-m', '0', '-d', outer, disk])
        shutil.rmtree(outer)
        init = (E / 'nura-init').read_text()
        init = init.replace('/dev/mmcblk0p24', '/dev/vda')
        for line in ['[ "$(cat /sys/class/block/mmcblk0p24/start)" = 7178240 ] || fail \'USERDATA start changed\'',
                     '[ "$(cat /sys/class/block/mmcblk0p24/size)" = 23584768 ] || fail \'USERDATA size changed\'']:
            assert init.count(line) == 1; init = init.replace(line, '# QEMU substitutes virtio block geometry')
        replacement = module('nura_init_fixture', 'on5xelte-nura-initramfs.py')
        rd, proof = replacement.build((a.service / 'kernel-input/original-initramfs.cpio.gz').read_bytes(), init.encode())
        ramdisk = tmp / 'initramfs'; ramdisk.write_bytes(rd)
        dts = (a.service / 'service-qemu/fixture.dts').read_text()
        cmdline = f'console=ttyAMA0,115200 nura.build={identity} clk_ignore_unused pd_ignore_unused panic=0 systemd.mask=serial-getty@ttyAMA0.service'
        dts = re.sub(r'bootargs = "[^"]*";', 'bootargs = "' + cmdline + '";', dts)
        dts = re.sub(r'\s*(?:kaslr-seed|rng-seed) = <[^;]*>;', '', dts)
        (out / 'fixture.dts').write_text(dts)
        run(['dtc', '-I', 'dts', '-O', 'dtb', '-o', out / 'fixture.dtb', out / 'fixture.dts'])
        sock = tmp / 'qmp.sock'
        command = ['qemu-system-aarch64', '-machine', 'virt,gic-version=2', '-cpu', 'cortex-a53',
                   '-smp', '4', '-m', '2048M', '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
                   '-nic', 'none', '-no-reboot', '-kernel', str(a.payload / 'Image'), '-initrd', str(ramdisk),
                   '-dtb', str(out / 'fixture.dtb'), '-qmp', f'unix:{sock},server=on,wait=off',
                   '-drive', f'if=none,id=rootfs,format=raw,file={disk}', '-device', 'virtio-blk-device,drive=rootfs']
        (out / 'command.json').write_text(json.dumps(command, indent=2))
        with (out / 'console.txt').open('wb') as log:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 900
                while time.monotonic() < deadline:
                    text = (out / 'console.txt').read_text(errors='replace')
                    if any(marker in text for marker in ['Kernel panic', 'NURA_FULL_UI_FAILED', 'NURA_BOOT_FAILED:']):
                        raise AssertionError(text[-12000:])
                    if 'NURA_GREETER_SETTLED' in text:
                        assert 'NURA_NATIVE_ARM32_PASS pointer_bits=32' in text, 'Native ARM32 execution not demonstrated'
                        break
                    assert proc.poll() is None, text[-10000:]
                    time.sleep(.5)
                else:
                    raise AssertionError('Full Nura graphical boot timed out: ' + text[-12000:])
                qmp = module('nura_ui_qmp', 'on5xelte-entry-stamp-qemu.py').QMP(sock)
                try:
                    qmp.call('stop')
                    qmp.call('pmemsave', {'val': 0x67000000, 'size': 0x384000, 'filename': str((out / 'framebuffer.bin').resolve())})
                finally:
                    qmp.close()
                pixels = (out / 'framebuffer.bin').read_bytes()
                module('nura_ui_png', 'on5xelte-framebuffer-audit.py').png(out / 'phosh.png', pixels)
                assert len(set(pixels)) > 10, 'Graphical-ready processes did not paint the framebuffer'
                colors = Counter(struct.iter_unpack('<I', pixels))
                # A startup spinner technically paints pixels but is not a
                # completed greeter. Keep the PNG even when this gate fails.
                assert len(pixels) // 4 - max(colors.values()) > len(pixels) // 400, 'Only a spinner or nearly blank background was rendered'
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill(); proc.wait()
    (out / 'result.json').write_text(json.dumps({'result': 'PASS', 'kernel': 'actual target Nura Image',
        'rootfs': 'actual generated Nura edge ext4 image with fixture-only serial observer',
        'init': 'production nura-init with explicit virtio geometry substitution',
        'arm32': 'Static ELF32 ARM executable completed natively under the target ARM64 kernel',
        'graphical_success': 'Current Phoc shell-state UP, Phrog or Phosh process, Wayland socket and DRM card; CI rechecks after 30 seconds',
        'framebuffer': 'actual simpledrm scanout RAM captured after 30 seconds with the graphical session still alive; non-background area exceeds 1%', 'CPU': 'Cortex-A53, four CPUs',
        'hardware': 'Exynos MMC/USB/input/PHY/Mali-T720 not emulated; fixture substitutes Pixman/Cairo, never GPU qualification', 'initramfs': proof}, indent=2) + '\n')

if __name__ == '__main__':
    main()
