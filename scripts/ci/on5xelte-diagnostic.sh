#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd "$(dirname "$0")/../.."
out="$PWD/dist/on5xelte-diagnostic"
mkdir -p "$out/qemu"

# A clean, blob-free build proves the diagnostic does not embed fixtures.
for blob in blob/Image blob/dtb blob/ramdisk; do
    if [[ -e "$blob" ]]; then
        echo "Use a clean checkout: unexpected payload $blob" >&2
        exit 1
    fi
done
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- virt_diagnostic_defconfig
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- silentoldconfig
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)"
cp uniLoader "$out/qemu/uniLoader.bin"
cp uniLoader.o "$out/qemu/uniLoader.elf"
cp .config "$out/qemu/resolved.config"
qemu-system-aarch64 --version > "$out/qemu/version.txt"
cat > "$out/qemu/command.sh" <<'CMD'
#!/usr/bin/env bash
cd "$(dirname "$0")"
timeout --signal=TERM 5s qemu-system-aarch64 -machine virt,gic-version=2 \
    -cpu cortex-a53 -m 256M -display none -monitor none -serial stdio -nic none \
    -no-reboot -kernel uniLoader.bin
CMD
set +e
bash "$out/qemu/command.sh" > "$out/qemu/console.txt" 2>&1
status=$?
set -e
cat "$out/qemu/console.txt"
[[ "$status" == 124 ]]
grep -q 'welcome to validloader .* on qemu-virt' "$out/qemu/console.txt"
grep -Fq "because bootloader shouldn't be complicated." "$out/qemu/console.txt"
grep -q 'DIAGNOSTIC READY - validloader is running' "$out/qemu/console.txt"
if grep -q 'Booting kernel' "$out/qemu/console.txt"; then
    echo 'Unexpected kernel handoff in diagnostic mode' >&2
    exit 1
fi
printf 'PASS: relocated QEMU diagnostic reached final marker; expected timeout=124\n' > "$out/qemu/result.txt"

make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- clean
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- on5xelte_diagnostic_defconfig
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- silentoldconfig
grep -qx '# CONFIG_EMBED_LINUX is not set' .config
grep -qx 'CONFIG_SIMPLE_FB=y' .config
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)"
cp uniLoader "$out/uniLoader.bin"
cp uniLoader.o "$out/uniLoader.elf"
cp .config "$out/resolved.config"
aarch64-linux-gnu-readelf -h -l uniLoader.o > "$out/elf-layout.txt"
aarch64-linux-gnu-nm -n uniLoader.o > "$out/symbols.txt"
{ aarch64-linux-gnu-gcc --version; aarch64-linux-gnu-ld --version; } > "$out/toolchain.txt"
python3 - <<'PY'
import hashlib, json, struct, subprocess
from pathlib import Path

out = Path('dist/on5xelte-diagnostic')
b = (out / 'uniLoader.bin').read_bytes()
assert b[56:60] == b'ARM\x64'
assert struct.unpack_from('<Q', b, 8)[0] == 0x80000
image_size = struct.unpack_from('<Q', b, 16)[0]
assert len(b) <= image_size < 0x100000
assert b'DIAGNOSTIC READY - validloader is running' in b
assert b'samsung-on5xelte' in b
assert not any(x in (out / 'symbols.txt').read_text() for x in [' boot_kernel', ' arch_load_kernel'])
manifest = {
    'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
    'target': 'SM-G570F/on5xelte', 'architecture': 'aarch64',
    'purpose': 'standalone diagnostic splash; no Linux payload',
    'kernel_embedded': False, 'hardware_boot_tested': False,
    'qemu': 'PASS: relocation + diagnostic marker; expected timeout 124',
    'qemu_limit': 'virt board with PL011, not emulation of Samsung display or bootloader',
    'text_base': '0x47000000', 'image_text_offset': '0x80000',
    'raw_binary_flashable': False,
}
(out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
(out / 'READ-ME-FIRST.txt').write_text(
    'Diagnostic validloader only; no Linux and no Alpine. Hardware not yet tested.\n'
    'Raw uniLoader.bin is NOT an Android boot image. Package locally with stock BOOT.\n'
    'Expected screen: DIAGNOSTIC READY - validloader is running. Reset to exit.\n'
    'QEMU only validates generic AArch64 startup, relocation and diagnostic stop.\n')
files = sorted(p for p in out.rglob('*') if p.is_file() and p.name != 'SHA256SUMS')
(out / 'SHA256SUMS').write_text(''.join(
    f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(out)}\n' for p in files))
PY
(cd "$out" && sha256sum --check SHA256SUMS)
