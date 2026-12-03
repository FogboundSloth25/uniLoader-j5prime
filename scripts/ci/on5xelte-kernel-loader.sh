#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd "$(dirname "$0")/../.."
project="$PWD"
out="$project/dist/on5xelte-kernel-loader"
mkdir -p "$out/kernel-input" "$out/qemu" blob
[[ "$KERNEL_RUN_ID" =~ ^[0-9]+$ ]]
gh api "repos/$GITHUB_REPOSITORY/actions/runs/$KERNEL_RUN_ID" > "$out/kernel-input-run.json"
artifact_name=$(python3 - "$out/kernel-input-run.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
assert r['conclusion'] == 'success' and r['status'] == 'completed'
assert r['name'] == 'J5 Prime first kernel - QEMU gate'
assert r['head_repository']['full_name'] == r['repository']['full_name']
print('on5xelte-kernel-smoke-' + r['head_sha'])
PY
)
gh run download "$KERNEL_RUN_ID" --repo "$GITHUB_REPOSITORY" --name "$artifact_name" --dir "$out/kernel-input"
(cd "$out/kernel-input" && sha256sum --check SHA256SUMS)
payload_entry=$(python3 - "$out/kernel-input" <<'PY'
from pathlib import Path
import json, struct, sys
out = Path(sys.argv[1])
m = json.loads((out / 'manifest.json').read_text())
assert m['kernel_commit'] == 'd3ea45613b621fe94bf77735ad3ccfeec168954c'
assert m['qemu_result'] == 'PASS: kernel and Alpine init reached'
assert m['alpine'] == '3.24.4/aarch64'
assert not m['network_or_SSH'] and not m['block_storage_support']
b = (out / 'Image').read_bytes()
assert b[56:60] == b'ARM\x64'
offset, size = struct.unpack_from('<QQ', b, 8)
entry = 0x50000000 + offset
assert entry + max(len(b), size) <= 0x52800000
print(hex(entry))
PY
)
cp "$out/kernel-input/Image" blob/Image
cp "$out/kernel-input/initramfs.cpio.gz" blob/ramdisk
qemu-system-aarch64 --version > "$out/qemu/version.txt"
cat > "$out/qemu/dump-dt-command.sh" <<'CMD'
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
qemu-system-aarch64 -machine virt,gic-version=2,dumpdtb=qemu/virt-unpacked.dtb \
    -cpu cortex-a53 -smp 1 -m 1024M -display none -monitor none -serial null -nic none \
    -kernel kernel-input/Image -initrd kernel-input/initramfs.cpio.gz \
    -append 'console=ttyAMA0,115200 rdinit=/init maxcpus=1 loglevel=8 panic=0'
CMD
bash "$out/qemu/dump-dt-command.sh"
dtc -I dtb -O dtb -o "$out/qemu/virt.dtb" "$out/qemu/virt-unpacked.dtb"
cp "$out/qemu/virt.dtb" blob/dtb
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- virt_kernel_smoke_defconfig
sed -i "s/^CONFIG_PAYLOAD_ENTRY=.*/CONFIG_PAYLOAD_ENTRY=$payload_entry/" .config
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- silentoldconfig
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)"
cp uniLoader "$out/qemu/uniLoader.bin"
cp uniLoader.o "$out/qemu/uniLoader.elf"
cp .config "$out/qemu/loader.config"
cat > "$out/qemu/command.sh" <<'CMD'
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
timeout --signal=TERM 30s qemu-system-aarch64 -machine virt,gic-version=2 \
    -cpu cortex-a53 -smp 1 -m 1024M -display none -monitor none -serial stdio \
    -nic none -no-reboot -kernel uniLoader.bin
CMD
set +e
bash "$out/qemu/command.sh" > "$out/qemu/console.txt" 2>&1
status=$?
set -e
cat "$out/qemu/console.txt"
[[ "$status" == 124 ]]
grep -q 'welcome to uniLoader .* on qemu-virt' "$out/qemu/console.txt"
grep -q 'Booting kernel' "$out/qemu/console.txt"
grep -q 'ON5XELTE ALPINE INIT REACHED' "$out/qemu/console.txt"
grep -q 'Alpine release: 3.24.4' "$out/qemu/console.txt"
if grep -q 'Kernel panic' "$out/qemu/console.txt"; then exit 1; fi
printf 'PASS: uniLoader relocation -> FDT initrd patch -> kernel -> Alpine init. QEMU virt only.\n' > "$out/qemu/result.txt"

make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- clean
dtc -I dts -O dtb -o "$out/on5xelte-smoke.dtb" devices/on5xelte/smoke.dts
cp devices/on5xelte/smoke.dts "$out/on5xelte-smoke.dts"
cp "$out/on5xelte-smoke.dtb" blob/dtb
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- on5xelte_kernel_smoke_defconfig
sed -i "s/^CONFIG_PAYLOAD_ENTRY=.*/CONFIG_PAYLOAD_ENTRY=$payload_entry/" .config
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- silentoldconfig
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)"
cp uniLoader "$out/uniLoader.bin"
cp uniLoader.o "$out/uniLoader.elf"
cp .config "$out/loader.config"
aarch64-linux-gnu-nm -n uniLoader.o > "$out/loader-symbols.txt"
python3 - "$out" <<'PY'
from pathlib import Path
import hashlib, json, struct, subprocess, sys
out = Path(sys.argv[1])
symbols = {}
for line in (out / 'loader-symbols.txt').read_text().splitlines():
    parts = line.split()
    if len(parts) == 3:
        symbols[parts[2]] = int(parts[0], 16)
b = (out / 'uniLoader.bin').read_bytes()
assert b[56:60] == b'ARM\x64'
assert struct.unpack_from('<Q', b, 8)[0] == 0x80000
base = symbols['_image_start']
assert base == 0x47000000
assert base + struct.unpack_from('<Q', b, 16)[0] < 0x50000000
payloads = {'kernel': out / 'kernel-input/Image', 'dtb': out / 'on5xelte-smoke.dtb', 'ramdisk': out / 'kernel-input/initramfs.cpio.gz'}
for symbol, path in payloads.items():
    data = path.read_bytes()
    offset = symbols[symbol] - base
    assert b[offset:offset+len(data)] == data, symbol + ' embedded bytes mismatch'
assert len(b) + 5 * 1024 * 1024 < 33554432
m = {'loader_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
     'target': 'SM-G570F/on5xelte', 'purpose': 'first Linux/Alpine init RAM-only test',
     'kernel_input': json.loads((out / 'kernel-input/manifest.json').read_text()),
     'raw_loader_sha256': hashlib.sha256(b).hexdigest(), 'raw_loader_bytes': len(b),
     'embedded_payloads': {k: {'sha256': hashlib.sha256(p.read_bytes()).hexdigest(), 'bytes': p.stat().st_size, 'offset': symbols[k]-base} for k,p in payloads.items()},
     'qemu_handoff': 'PASS', 'phone_kernel_boot_tested': False,
     'raw_binary_flashable': False, 'network_or_SSH': False,
     'physical_marker': 'ON5XELTE ALPINE INIT REACHED',
     'framebuffer_hypothesis': 'Firmware mapping remains at accepted diagnostic address/layout; native panel/clock drivers absent.'}
(out / 'manifest.json').write_text(json.dumps(m, indent=2) + '\n')
(out / 'READ-ME.txt').write_text('Raw phone loader is NOT a flashable boot.img. Package locally with verified stock BOOT.\nFirst Linux/Alpine init RAM-only trial; no network, SSH or block support.\nQEMU passed loader -> kernel -> init; phone kernel boot remains untested.\nObserve physical marker for at most one minute, then return to TWRP.\n')
files = sorted(p for p in out.rglob('*') if p.is_file() and p != out / 'SHA256SUMS')
(out / 'SHA256SUMS').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+str(p.relative_to(out))+'\n' for p in files))
PY
(cd "$out" && sha256sum --check SHA256SUMS)
