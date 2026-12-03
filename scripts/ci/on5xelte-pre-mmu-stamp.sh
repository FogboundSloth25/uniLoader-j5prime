#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd "$(dirname "$0")/../.."
project="$PWD"
out="$project/dist/on5xelte-pre-mmu-stamp"
build="$project/artifacts/on5xelte-pre-mmu-stamp"
base="$build/baseline"
mkdir -p "$out/kernel-input" "$out/qemu" "$base" blob
baseline_commit=55db3e6d6f2cc6c3a5cffcf7a1fd1df23ab214c4
kernel_commit=fe6ff8d5d675c01793b9f051d16055dd4aa75244
gh api "repos/$GITHUB_REPOSITORY/actions/runs/47158121208" > "$out/baseline-run.json"
python3 - "$out/baseline-run.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
assert r['status'] == 'completed' and r['conclusion'] == 'success'
assert r['head_sha'] == '55db3e6d6f2cc6c3a5cffcf7a1fd1df23ab214c4'
assert r['head_repository']['full_name'] == r['repository']['full_name']
PY
gh run download 47158121208 --repo "$GITHUB_REPOSITORY" \
    --name "on5xelte-kernel-loader-$baseline_commit" --dir "$base"
(cd "$base" && sha256sum --check SHA256SUMS)
# Loader source/config stays at the already QEMU-qualified validloader baseline.
git fetch --depth=1 origin "$baseline_commit"
git diff --exit-code "$baseline_commit" HEAD -- arch board soc main drivers lib include \
    Makefile Kconfig configs/on5xelte_kernel_smoke_defconfig configs/virt_kernel_smoke_defconfig
cp "$base/manifest.json" "$out/baseline-manifest.json"
cp "$base/kernel-input/initramfs.cpio.gz" "$out/kernel-input/initramfs.cpio.gz"
cp "$base/kernel-input/resolved.config" "$out/kernel-input/baseline.config"
cp "$base/on5xelte-smoke.dtb" "$out/on5xelte-smoke.dtb"
cp "$base/on5xelte-smoke.dts" "$out/on5xelte-smoke.dts"
cp experiments/on5xelte-pre-mmu-stamp/spec.json "$out/stamp-spec.json"
cp experiments/on5xelte-pre-mmu-stamp/pre-mmu-stamp.patch "$out/kernel-input/entry-stamp.patch"
git init "$build/linux"
git -C "$build/linux" remote add origin https://github.com/torvalds/linux.git
git -C "$build/linux" fetch --depth=1 origin refs/tags/v7.4-rc5
[[ "$(git -C "$build/linux" rev-parse FETCH_HEAD)" == c8cbaa094f4f7cc4e4d5a1e3ea7be5dfb362dcbb ]]
git -C "$build/linux" checkout --detach FETCH_HEAD
[[ "$(git -C "$build/linux" rev-parse HEAD)" == "$kernel_commit" ]]
[[ "$(git -C "$build/linux" hash-object arch/arm64/kernel/head.S)" == d6ba3c0af811901595f13455dca38bd16890444e ]]
[[ "$(git -C "$build/linux" hash-object arch/arm64/Kconfig)" == 9b08b2457a555fe7054692a6ef66591d780c934e ]]
[[ "$(git -C "$build/linux" hash-object arch/arm64/mm/proc.S)" == 62e790a2a779c28c9fcbdd4bd1788564f748edaf ]]
git -C "$build/linux" apply --check "$out/kernel-input/entry-stamp.patch"
git -C "$build/linux" apply "$out/kernel-input/entry-stamp.patch"
cp "$out/kernel-input/baseline.config" "$build/linux/.config"
printf '\nCONFIG_ON5XELTE_PRE_MMU_STAMP=y\n' >> "$build/linux/.config"
make -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- olddefconfig
cp "$build/linux/.config" "$out/kernel-input/resolved.config"
python3 - "$out/kernel-input" <<'PY'
from pathlib import Path
import re, sys
p = Path(sys.argv[1])
def options(path):
    result = {}
    for line in path.read_text().splitlines():
        if line.startswith('CONFIG_'):
            key, value = line.split('=', 1)
            result[key] = value
        else:
            m = re.fullmatch(r'# (CONFIG_\w+) is not set', line)
            if m:
                result[m[1]] = 'n'
    return result
base = options(p / 'baseline.config')
actual = options(p / 'resolved.config')
assert actual.pop('CONFIG_ON5XELTE_PRE_MMU_STAMP') == 'y'
assert actual == base, {k: (base.get(k), actual.get(k)) for k in base.keys() | actual.keys() if base.get(k) != actual.get(k)}
PY
make -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- arch/arm64/kernel/head.o | tee "$out/kernel-input/head-build.txt"
make -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)" Image > "$out/kernel-input/image-build.txt" 2>&1
cp "$build/linux/arch/arm64/boot/Image" "$out/kernel-input/Image"
cp "$build/linux/System.map" "$out/kernel-input/System.map"
make -s -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- kernelrelease > "$out/kernel-input/kernelrelease.txt"
grep -qE '^7[.]4[.]0-rc5-on5xelte-smoke[+]*$' "$out/kernel-input/kernelrelease.txt"
aarch64-linux-gnu-objdump -d "$build/linux/arch/arm64/kernel/head.o" > "$out/kernel-input/head-disassembly.txt"
{ aarch64-linux-gnu-gcc --version; aarch64-linux-gnu-ld --version; } > "$out/kernel-input/toolchain.txt"
python3 - "$out" <<'PY'
from pathlib import Path
import hashlib, json, struct, sys
out = Path(sys.argv[1])
symbols = {}
for line in (out / 'kernel-input/System.map').read_text().splitlines():
    fields = line.split()
    if len(fields) == 3:
        symbols[fields[2]] = int(fields[0], 16)
b = bytearray((out / 'kernel-input/Image').read_bytes())
assert b[56:60] == b'ARM\x64'
offset, size = struct.unpack_from('<QQ', b, 8)
assert offset == 0 and 0x50000000 + max(size, len(b)) <= 0x52800000
entry = symbols['primary_entry'] - symbols['_text']
site = symbols['on5xelte_pre_mmu_probe_branch'] - symbols['_text']
probe = symbols['on5xelte_pre_mmu_stamp'] - symbols['_text']
hold = symbols['on5xelte_pre_mmu_stamp_hold'] - symbols['_text']
def branch_target(at, opcode):
    word = struct.unpack_from('<I', b, at)[0]
    assert word >> 26 == opcode
    immediate = word & 0x3ffffff
    if immediate & 0x2000000:
        immediate -= 0x4000000
    return at + immediate * 4
assert branch_target(entry, 37) == symbols['record_mmu_state'] - symbols['_text']
assert branch_target(site - 4, 37) == symbols['__cpu_setup'] - symbols['_text']
assert branch_target(site, 5) == probe
assert branch_target(site + 4, 5) == symbols['__primary_switch'] - symbols['_text']
word = struct.unpack_from('<I', b, site)[0]
def literal(name):
    at = symbols[name] - symbols['_text']
    assert 0 <= at <= len(b) - 8
    return struct.unpack_from('<Q', b, at)[0]
expected_sctlr = literal('on5xelte_pre_mmu_expected_sctlr')
expected_el1 = literal('on5xelte_pre_mmu_expected_el1')
assert expected_sctlr == 0x0200002034f4d91d and expected_el1 == 0xe11
layout = {'entry_offset': entry, 'probe_branch_offset': site, 'probe_offset': probe,
          'hold_offset': hold, 'hold_physical': 0x50000000 + hold,
          'boot_args_physical': 0x50000000 + symbols['boot_args'] - symbols['_text'],
          'expected_prepared_sctlr': expected_sctlr, 'expected_EL1_boot_mode': expected_el1,
          'branch_word': hex(word), 'Image_bytes': len(b), 'Image_memory_size': size,
          'verified_site': 'BL __cpu_setup; new B probe; original B __primary_switch',
          'original_primary_entry': 'BL record_mmu_state, no earlier diagnostic hold'}
(out / 'stamp-layout.json').write_text(json.dumps(layout, indent=2) + '\n')
struct.pack_into('<I', b, site, 0xd503201f)  # NOP only the new branch, preserving the original tail branch.
(out / 'qemu/probe-disabled-Image').write_bytes(b)
PY
# Only the generic QEMU DT reserves this RAM for byte-for-byte observation.
dtc -I dtb -O dts -o "$out/qemu/virt.dts" "$base/qemu/virt.dtb"
python3 - "$out/qemu/virt.dts" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
s = p.read_text()
assert s.startswith('/dts-v1/;')
p.write_text(s.replace('/dts-v1/;', '/dts-v1/;\n/memreserve/ 0x67000000 0x384000;', 1))
PY
dtc -I dts -O dtb -o "$out/qemu/virt.dtb" "$out/qemu/virt.dts"
qemu-system-aarch64 --version > "$out/qemu/version.txt"
cp "$out/kernel-input/initramfs.cpio.gz" blob/ramdisk
cp "$out/qemu/virt.dtb" blob/dtb
for variant in disabled enabled; do
    make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- clean
    if [[ "$variant" == disabled ]]; then
        cp "$out/qemu/probe-disabled-Image" blob/Image
        expectation=init
    else
        cp "$out/kernel-input/Image" blob/Image
        expectation=stamp
    fi
    cp "$base/qemu/loader.config" .config
    sed -i '/^# CONFIG_ARM64_HANDOFF_TEST_DCACHE is not set$/d' .config
    printf '\nCONFIG_ARM64_HANDOFF_TEST_DCACHE=y\n# CONFIG_ARM64_HANDOFF_TEST_REFUSAL is not set\n' >> .config
    make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- silentoldconfig
    make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)"
    mkdir -p "$out/qemu/$variant"
    cp uniLoader "$out/qemu/$variant/uniLoader.bin"
    cp uniLoader.o "$out/qemu/$variant/uniLoader.elf"
    cp .config "$out/qemu/$variant/loader.config"
    python3 scripts/ci/on5xelte-pre-mmu-stamp-qemu.py --loader "$out/qemu/$variant/uniLoader.bin" \
        --out "$out/qemu/$variant" --spec "$out/stamp-spec.json" \
        --layout "$out/stamp-layout.json" --expect "$expectation"
done
# Only the genuine probe-enabled Image and the unchanged physical DT go to the phone.
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- clean
cp "$out/kernel-input/Image" blob/Image
cp "$out/on5xelte-smoke.dtb" blob/dtb
cp "$base/loader.config" .config
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- silentoldconfig
if grep -qE '^CONFIG_ARM64_HANDOFF_TEST_.*=y$' .config; then exit 1; fi
cmp .config "$base/loader.config"
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)"
cp uniLoader "$out/uniLoader.bin"
cp uniLoader.o "$out/uniLoader.elf"
cp .config "$out/loader.config"
aarch64-linux-gnu-nm -n uniLoader.o > "$out/loader-symbols.txt"
python3 - "$out" "$base" <<'PY'
from pathlib import Path
import hashlib, json, struct, subprocess, sys
out, base = map(Path, sys.argv[1:])
symbols = {}
for line in (out / 'loader-symbols.txt').read_text().splitlines():
    parts = line.split()
    if len(parts) == 3:
        symbols[parts[2]] = int(parts[0], 16)
b = (out / 'uniLoader.bin').read_bytes()
start = symbols['_image_start']
assert start == 0x47000000 and b[56:60] == b'ARM\x64'
assert struct.unpack_from('<Q', b, 8)[0] == 0x80000
assert start + struct.unpack_from('<Q', b, 16)[0] < 0x50000000
payloads = {'kernel': out / 'kernel-input/Image', 'ramdisk': out / 'kernel-input/initramfs.cpio.gz', 'dtb': out / 'on5xelte-smoke.dtb'}
embedded = {}
for key, path in payloads.items():
    data = path.read_bytes()
    offset = symbols[key] - start
    assert b[offset:offset + len(data)] == data
    embedded[key] = {'offset': offset, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
assert payloads['ramdisk'].read_bytes() == (base / 'kernel-input/initramfs.cpio.gz').read_bytes()
assert payloads['dtb'].read_bytes() == (base / 'on5xelte-smoke.dtb').read_bytes()
assert len(b) + 5 * 1024 * 1024 < 33554432
for variant in ('disabled', 'enabled'):
    assert json.loads((out / f'qemu/{variant}/result.json').read_text())['result'] == 'PASS'
kernel = json.loads((base / 'kernel-input/manifest.json').read_text())
kernel['baseline_kernel_project_commit'] = kernel['loader_project_commit']
kernel['loader_project_commit'] = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
kernel.update(kernel_is_modified=True, kernel_entry_patch_sha256=hashlib.sha256((out / 'kernel-input/entry-stamp.patch').read_bytes()).hexdigest(),
              kernelrelease=(out / 'kernel-input/kernelrelease.txt').read_text().strip(),
              qemu_result='PASS: post-__cpu_setup pixels/PC/live registers/boot_args; disabled-probe control reached actual init',
              boundary='QEMU actual post-CPU-setup stamp/hold and disabled-probe init control; no Samsung scanout qualification',
              image_memory_size=json.loads((out / 'stamp-layout.json').read_text())['Image_memory_size'])
(out / 'kernel-input/manifest.json').write_text(json.dumps(kernel, indent=2) + '\n')
m = {'loader_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
     'target': 'SM-G570F/on5xelte', 'purpose': 'linux-pre-mmu-stamp-hold-v1',
     'kernel_input': kernel, 'raw_loader_sha256': hashlib.sha256(b).hexdigest(), 'raw_loader_bytes': len(b),
     'embedded_payloads': embedded, 'qemu_handoff': 'PASS',
     'qemu_pre_mmu_stamp': 'PASS', 'qemu_probe_disabled_init': 'PASS',
     'phone_kernel_boot_tested': False, 'raw_binary_flashable': False,
     'network_or_SSH': False, 'physical_marker': 'MMU PREPARED inside a cyan frame; intentional hold',
     'boundary': 'QEMU verified actual framebuffer RAM bytes, PC and late live-register/boot-argument contract; Samsung scanout untested; no full boot expected'}
(out / 'manifest.json').write_text(json.dumps(m, indent=2) + '\n')
(out / 'READ-ME.txt').write_text('DIAGNOSTIC KERNEL: actual post-__cpu_setup stamp and intentional hold. No Alpine boot expected.\nRaw loader is NOT a flashable BOOT; private stock packaging required.\nProbe-disabled QEMU control reached actual Alpine init; enabled probe matched RAM/PC/arguments.\nPhone scanout at this later boundary remains untested. Original Alpine initramfs and phone DT unchanged.\n')
files = sorted(p for p in out.rglob('*') if p.is_file() and p != out / 'SHA256SUMS')
(out / 'SHA256SUMS').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest() + '  ' + str(p.relative_to(out)) + '\n' for p in files))
PY
(cd "$out" && sha256sum --check SHA256SUMS)
