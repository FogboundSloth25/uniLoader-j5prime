#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd "$(dirname "$0")/../.."

# Deliberately synthetic link fixtures, NEVER a kernel or a phone DTB.
# Use a disposable checkout: this script replaces the ignored blob inputs.
mkdir -p blob
python3 - <<'PY'
import gzip
from pathlib import Path

Path('blob/Image').write_bytes(bytes.fromhex('5f2003d5ffffff17'))  # wfe; b .-4
Path('blob/compile-check.dts').write_text('''/dts-v1/;
/ {
    compatible = "uniloader,compile-check-only";
    model = "SYNTHETIC BUILD FIXTURE - DO NOT FLASH";
    chosen {};
};
''')
# A valid empty newc archive; no init, no rootfs, no secrets.
name = b'TRAILER!!!\0'
fields = [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(name), 0]
archive = b'070701' + b''.join(f'{n:08x}'.encode() for n in fields) + name
archive += b'\0' * (-len(archive) % 4)
Path('blob/ramdisk').write_bytes(gzip.compress(archive, mtime=0))
PY
dtc -I dts -O dtb -o blob/dtb blob/compile-check.dts
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- on5xelte_defconfig
grep -qx 'CONFIG_EXYNOS_7570=y' .config
grep -qx 'CONFIG_SAMSUNG_ON5XELTE=y' .config
grep -qx '# CONFIG_SIMPLE_FB is not set' .config
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)"

out=dist/on5xelte-compile-only
mkdir -p "$out"
cp uniLoader "$out/uniLoader.bin"
cp uniLoader.o "$out/uniLoader.elf"
cp uniLoader.gz "$out/uniLoader.bin.gz"
cp .config "$out/resolved.config"
cp configs/on5xelte_defconfig "$out/"
aarch64-linux-gnu-readelf -h -l uniLoader.o > "$out/elf-layout.txt"
aarch64-linux-gnu-nm -n uniLoader.o > "$out/symbols.txt"
{
    aarch64-linux-gnu-gcc --version
    aarch64-linux-gnu-ld --version
    make --version
    dtc --version
} > "$out/toolchain.txt"
python3 - <<'PY'
import gzip, hashlib, json, struct, subprocess
from pathlib import Path

out = Path('dist/on5xelte-compile-only')
elf = (out / 'uniLoader.elf').read_bytes()
assert elf[:6] == b'\x7fELF\x02\x01' and struct.unpack_from('<H', elf, 18)[0] == 183
assert gzip.decompress((out / 'uniLoader.bin.gz').read_bytes()) == (out / 'uniLoader.bin').read_bytes()
manifest = {
    'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
    'target': 'samsung-on5xelte', 'model': 'SM-G570F', 'architecture': 'aarch64',
    'status': 'COMPILE_ONLY_DO_NOT_FLASH', 'real_kernel_embedded': False,
    'synthetic_payloads': {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in map(Path, ['blob/Image', 'blob/dtb', 'blob/ramdisk'])},
    'hardware_boot_tested': False,
}
(out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
(out / 'DO-NOT-FLASH.txt').write_text(
    'COMPILE CHECK ONLY. Synthetic kernel, DTB and initramfs.\n'
    'No Linux or Alpine is included. No framebuffer console is enabled.\n'
    'No phone boot, boot-image packaging, memory-map or hardware validation has passed.\n'
    'The addresses inherited from the J4 compile configuration are provisional.\n')
files = sorted(p for p in out.iterdir() if p.is_file() and p.name != 'SHA256SUMS')
(out / 'SHA256SUMS').write_text(''.join(
    f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n' for p in files))
PY
(cd "$out" && sha256sum --check SHA256SUMS)
