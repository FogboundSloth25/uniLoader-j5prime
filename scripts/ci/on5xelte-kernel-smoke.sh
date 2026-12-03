#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd "$(dirname "$0")/../.."
project="$PWD"
out="$project/dist/on5xelte-kernel-smoke"
build="$project/artifacts/on5xelte-kernel-smoke"
mkdir -p "$out/qemu" "$build"
kernel_revision=fe6ff8d5d675c01793b9f051d16055dd4aa75244
kernel_tag=v7.4-rc5
kernel_tag_object=c8cbaa094f4f7cc4e4d5a1e3ea7be5dfb362dcbb
alpine_file=alpine-minirootfs-3.24.4-aarch64.tar.gz
alpine_sha256=4b14c18f7e90a063b61462ea1462a5732c154bf6adad594974fe6487cd98a8de

git init "$build/linux"
git -C "$build/linux" remote add origin https://github.com/torvalds/linux.git
git -C "$build/linux" fetch --depth=1 origin "refs/tags/$kernel_tag"
[[ "$(git -C "$build/linux" rev-parse FETCH_HEAD)" == "$kernel_tag_object" ]]
git -C "$build/linux" checkout --detach FETCH_HEAD
[[ "$(git -C "$build/linux" rev-parse HEAD)" == "$kernel_revision" ]]
cp kernel/on5xelte/smoke.config "$out/requested.config"
cp kernel/on5xelte/init "$out/init"

# Validate option names against this exact tree before paying for a build.
python3 - "$build/linux" <<'PY'
from pathlib import Path
import re, sys
tree = Path(sys.argv[1])
defined = set()
for path in tree.rglob('Kconfig*'):
    if path.is_file():
        defined.update(re.findall(r'^\s*(?:menuconfig|config)\s+(\w+)', path.read_text(errors='replace'), re.M))
requested = re.findall(r'^(?:# )?CONFIG_(\w+)(?:=| is not set)', Path('kernel/on5xelte/smoke.config').read_text(), re.M)
missing = sorted(set(requested) - defined)
if missing:
    raise SystemExit('Undefined Kconfig options: ' + ', '.join(missing))
PY
make -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- \
    KCONFIG_ALLCONFIG="$project/kernel/on5xelte/smoke.config" allnoconfig
cp "$build/linux/.config" "$out/resolved.config"
python3 - "$out" <<'PY'
from pathlib import Path
import sys
out = Path(sys.argv[1])
actual = set((out / 'resolved.config').read_text().splitlines())
for line in (out / 'requested.config').read_text().splitlines():
    if line.startswith('# CONFIG_'):
        name = line.split()[1]
        if name + '=y' in actual or name + '=m' in actual:
            raise SystemExit('Disabled subsystem became enabled: ' + name)
    elif line.startswith('CONFIG_') and line not in actual:
        raise SystemExit('Kconfig request did not take effect: ' + line)
PY
make -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)" Image
cp "$build/linux/arch/arm64/boot/Image" "$out/Image"
cp "$build/linux/System.map" "$out/System.map"
make -s -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- kernelrelease > "$out/kernelrelease.txt"
grep -qE '^7[.]4[.]0-rc5-on5xelte-smoke[+]*$' "$out/kernelrelease.txt"
{ aarch64-linux-gnu-gcc --version; aarch64-linux-gnu-ld --version; } > "$out/toolchain.txt"

curl --fail --location --retry 3 \
    "https://dl-cdn.alpinelinux.org/alpine/v3.24/releases/aarch64/$alpine_file" -o "$build/$alpine_file"
printf '%s  %s\n' "$alpine_sha256" "$build/$alpine_file" | sha256sum --check
mkdir "$build/rootfs"
tar --extract --gzip --file "$build/$alpine_file" --directory "$build/rootfs" --no-same-owner
install -m 0755 kernel/on5xelte/init "$build/rootfs/init"
mkdir -p "$build/rootfs/dev"
sudo mknod -m 600 "$build/rootfs/dev/console" c 5 1
(cd "$build/rootfs" && find . -print0 | LC_ALL=C sort -z | cpio --null -o --format=newc --owner=0:0) \
    | gzip -n -9 > "$out/initramfs.cpio.gz"
qemu-system-aarch64 --version > "$out/qemu/version.txt"
# Negative control: a missing init must never satisfy the acceptance marker.
cat > "$out/qemu/missing-init-command.sh" <<'CMD'
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
timeout --signal=TERM 10s qemu-system-aarch64 -machine virt,gic-version=2 \
    -cpu cortex-a53 -smp 1 -m 1024M -display none -monitor none -serial stdio \
    -nic none -no-reboot -kernel Image -initrd initramfs.cpio.gz \
    -append 'console=ttyAMA0,115200 rdinit=/missing-init init=/missing-init maxcpus=1 loglevel=8 panic=0'
CMD
set +e
bash "$out/qemu/missing-init-command.sh" > "$out/qemu/missing-init-console.txt" 2>&1
negative_status=$?
set -e
[[ "$negative_status" == 124 ]]
grep -q 'Kernel panic' "$out/qemu/missing-init-console.txt"
if grep -q 'ON5XELTE ALPINE INIT REACHED' "$out/qemu/missing-init-console.txt"; then exit 1; fi
cat > "$out/qemu/command.sh" <<'CMD'
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
timeout --signal=TERM 30s qemu-system-aarch64 -machine virt,gic-version=2 \
    -cpu cortex-a53 -smp 1 -m 1024M -display none -monitor none -serial stdio \
    -nic none -no-reboot -kernel Image -initrd initramfs.cpio.gz \
    -append 'console=ttyAMA0,115200 rdinit=/init maxcpus=1 loglevel=8 panic=0'
CMD
set +e
bash "$out/qemu/command.sh" > "$out/qemu/console.txt" 2>&1
status=$?
set -e
cat "$out/qemu/console.txt"
[[ "$status" == 124 ]]
grep -q 'ON5XELTE ALPINE INIT REACHED' "$out/qemu/console.txt"
grep -q 'Alpine release: 3.24.4' "$out/qemu/console.txt"
grep -q -- '-on5xelte-smoke' "$out/qemu/console.txt"
if grep -q 'Kernel panic' "$out/qemu/console.txt"; then exit 1; fi
printf 'PASS: missing-init negative control panicked without marker; actual candidate kernel and Alpine initramfs reached init; timeout124 is the intentional holding loop.\n' > "$out/qemu/result.txt"

python3 - "$out" "$kernel_revision" "$alpine_sha256" <<'PY'
from pathlib import Path
import hashlib, json, struct, subprocess, sys
out = Path(sys.argv[1])
image = (out / 'Image').read_bytes()
assert image[56:60] == b'ARM\x64'
text_offset, image_size = struct.unpack_from('<QQ', image, 8)
# Provisional destination is within a stock-derived hole below TIMA.
entry = 0x50000000 + text_offset
assert entry + max(len(image), image_size) <= 0x52800000
assert len(image) + (out / 'initramfs.cpio.gz').stat().st_size < 24 * 1024 * 1024
manifest = {
    'loader_project_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
    'kernel_repository': 'torvalds/linux', 'kernel_commit': sys.argv[2],
    'kernel_tag': 'v7.4-rc5',
    'kernel_tag_object': 'c8cbaa094f4f7cc4e4d5a1e3ea7be5dfb362dcbb',
    'kernelrelease': (out / 'kernelrelease.txt').read_text().strip(),
    'alpine': '3.24.4/aarch64', 'alpine_minirootfs_sha256': sys.argv[3],
    'image_text_offset': text_offset, 'image_memory_size': image_size,
    'provisional_payload_entry': entry,
    'qemu_result': 'PASS: kernel and Alpine init reached',
    'boundary': 'QEMU virt/cortex-a53/PL011; no Samsung hardware, loader handoff or phone DT exercised',
    'network_or_SSH': False, 'block_storage_support': False,
    'flashable': False, 'phone_kernel_boot_tested': False,
}
(out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
(out / 'READ-ME.txt').write_text('Kernel/initramfs QEMU gate only. NOT a flashable phone image.\nNo phone kernel boot, network or SSH is claimed. Phone DT and uniLoader integration are separate required gates.\n')
files = sorted(p for p in out.rglob('*') if p.is_file() and p.name != 'SHA256SUMS')
(out / 'SHA256SUMS').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+str(p.relative_to(out))+'\n' for p in files))
PY
(cd "$out" && sha256sum --check SHA256SUMS)
