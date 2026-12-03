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
assert m['kernel_repository'] == 'torvalds/linux'
assert m['kernel_tag'] == 'v7.4-rc5'
assert m['kernel_commit'] == 'fe6ff8d5d675c01793b9f051d16055dd4aa75244'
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
grep -q 'welcome to validloader .* on qemu-virt' "$out/qemu/console.txt"
grep -Fq "because bootloader shouldn't be complicated." "$out/qemu/console.txt"
grep -q 'Booting kernel' "$out/qemu/console.txt"
grep -q 'ON5XELTE ALPINE INIT REACHED' "$out/qemu/console.txt"
grep -q 'Alpine release: 3.24.4' "$out/qemu/console.txt"
if grep -q 'Kernel panic' "$out/qemu/console.txt"; then exit 1; fi
grep -q 'ARM64 CACHE READY: MMU=0 D-cache=0 PoC cleaned' "$out/qemu/console.txt"
grep -q 'ENTRY TRACE: copied kernel/initrd and FDT magic OK' "$out/qemu/console.txt"
grep -q 'ENTRY TRACE: BRANCH NEXT' "$out/qemu/console.txt"
python3 - "$out/qemu/console.txt" <<'PY'
from pathlib import Path
import re, sys
s = Path(sys.argv[1]).read_text()
m = re.search(r'CNTVCT delta=([0-9a-f]+):([0-9a-f]+)', s)
assert m and (int(m[1], 16) << 32 | int(m[2], 16)) > 0
PY

# Reproduce the observed C=1 guard failure, then run the repair under the
# identical fixture. These flags are confined to the QEMU builds below.
for fixture in legacy-refusal cache-on; do
    make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- clean
    make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- virt_kernel_smoke_defconfig
    sed -i "s/^CONFIG_PAYLOAD_ENTRY=.*/CONFIG_PAYLOAD_ENTRY=$payload_entry/" .config
    sed -i '/^# CONFIG_ARM64_HANDOFF_TEST_DCACHE is not set$/d' .config
    printf '\nCONFIG_ARM64_HANDOFF_TEST_DCACHE=y\n' >> .config
    if [[ "$fixture" == legacy-refusal ]]; then
        printf 'CONFIG_ARM64_HANDOFF_TEST_REFUSAL=y\n' >> .config
    else
        printf '# CONFIG_ARM64_HANDOFF_TEST_REFUSAL is not set\n' >> .config
    fi
    make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- silentoldconfig
    make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)"
    mkdir -p "$out/qemu/$fixture"
    cp uniLoader "$out/qemu/$fixture/uniLoader.bin"
    cp uniLoader.o "$out/qemu/$fixture/uniLoader.elf"
    cp .config "$out/qemu/$fixture/loader.config"
    cp "$out/qemu/command.sh" "$out/qemu/$fixture/command.sh"
    set +e
    bash "$out/qemu/$fixture/command.sh" > "$out/qemu/$fixture/console.txt" 2>&1
    status=$?
    set -e
    cat "$out/qemu/$fixture/console.txt"
    [[ "$status" == 124 ]]
    grep -q 'QEMU FIXTURE: SCTLR.C=1 with MMU off' "$out/qemu/$fixture/console.txt"
    if [[ "$fixture" == legacy-refusal ]]; then
        grep -q 'LEGACY GUARD: refusing cache-on kernel jump' "$out/qemu/$fixture/console.txt"
        if grep -qE 'ARM64 CACHE READY|ON5XELTE ALPINE INIT REACHED' "$out/qemu/$fixture/console.txt"; then exit 1; fi
    else
        grep -q 'ARM64 CACHE READY: MMU=0 D-cache=0 PoC cleaned' "$out/qemu/$fixture/console.txt"
        grep -q 'ON5XELTE ALPINE INIT REACHED' "$out/qemu/$fixture/console.txt"
        grep -q 'Alpine release: 3.24.4' "$out/qemu/$fixture/console.txt"
        if grep -qE 'Kernel panic|refusing .*jump' "$out/qemu/$fixture/console.txt"; then exit 1; fi
    fi
done

# Positive control for the exception observer: replace only the first Image
# instruction with BRK #0x531 in a separately labelled QEMU-only loader.
# The untouched kernel input is restored before the phone build below.
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- clean
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- virt_kernel_smoke_defconfig
sed -i "s/^CONFIG_PAYLOAD_ENTRY=.*/CONFIG_PAYLOAD_ENTRY=$payload_entry/" .config
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- silentoldconfig
mkdir -p "$out/qemu/entry-brk"
python3 - "$out/kernel-input/Image" "$out/qemu/entry-brk/kernel-patch.json" <<'PY'
from pathlib import Path
import hashlib, json, struct, sys
b = bytearray(Path(sys.argv[1]).read_bytes())
original = bytes(b[:4])
struct.pack_into('<I', b, 0, 0xd4200000 | (0x531 << 5))
Path('blob/Image').write_bytes(b)
Path(sys.argv[2]).write_text(json.dumps({
    'purpose': 'QEMU-only first Image instruction BRK; NEVER a phone payload',
    'offset': 0, 'original_bytes': original.hex(), 'BRK_immediate': '0x531',
    'fixture_sha256': hashlib.sha256(b).hexdigest(),
    'expected_ESR': '0xf2000531', 'expected_ELR': '0x50000000',
}, indent=2) + '\n')
PY
make ARCH=aarch64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)"
cp uniLoader "$out/qemu/entry-brk/uniLoader.bin"
cp uniLoader.o "$out/qemu/entry-brk/uniLoader.elf"
cp .config "$out/qemu/entry-brk/loader.config"
cp "$out/qemu/command.sh" "$out/qemu/entry-brk/command.sh"
set +e
bash "$out/qemu/entry-brk/command.sh" > "$out/qemu/entry-brk/console.txt" 2>&1
status=$?
set -e
cat "$out/qemu/entry-brk/console.txt"
[[ "$status" == 124 ]]
grep -q 'EARLY EL1 EXCEPTION vector=4 ESR=f2000531 EC=3c' "$out/qemu/entry-brk/console.txt"
grep -q 'ELR=0:50000000' "$out/qemu/entry-brk/console.txt"
grep -q 'TRACE STOP: record screen' "$out/qemu/entry-brk/console.txt"
if grep -qE 'ON5XELTE ALPINE INIT REACHED|Kernel panic' "$out/qemu/entry-brk/console.txt"; then exit 1; fi
cp "$out/kernel-input/Image" blob/Image
cmp "$out/kernel-input/Image" blob/Image
printf 'PASS: normal/C1 actual Alpine init, legacy C1 refusal, first-Image BRK caught with exact ESR/ELR. QEMU does not qualify physical cache/display or post-MMU exception coverage.\n' > "$out/qemu/result.txt"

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
grep -q '^CONFIG_ARM64_HANDOFF_CACHE=y$' "$out/loader.config"
grep -q '^CONFIG_ARM64_HANDOFF_TRACE=y$' "$out/loader.config"
if grep -qE '^CONFIG_ARM64_HANDOFF_TEST_.*=y$' "$out/loader.config"; then exit 1; fi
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
assert symbols['arm64_trace_vectors'] % 2048 == 0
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
     'qemu_cache_fixture': 'PASS: legacy refusal reproduced; cache preparation reached actual Alpine init',
     'qemu_entry_trace': 'PASS: first Image BRK caught with exact ESR/ELR; normal and C1 actual Alpine init reached',
     'entry_trace_boundary': 'EL1 physical vectors only while MMU off; not proof against post-MMU exceptions/reset/deadlock',
     'entry_trace_phone_payload': 'Original kernel and initramfs unchanged; BRK fixture absent from phone payload',
     'cache_boundary': 'QEMU exercises instructions and software control flow, not Exynos physical cache coherency',
     'raw_binary_flashable': False, 'network_or_SSH': False,
     'physical_marker': 'ON5XELTE ALPINE INIT REACHED',
     'framebuffer_hypothesis': 'Firmware mapping remains at accepted diagnostic address/layout; native panel/clock drivers absent.'}
(out / 'manifest.json').write_text(json.dumps(m, indent=2) + '\n')
(out / 'READ-ME.txt').write_text('Raw phone loader is NOT a flashable boot.img. Package locally with verified stock BOOT.\nFirst Linux/Alpine init RAM-only trial; no network, SSH or block support.\nQEMU passed loader -> kernel -> init; phone kernel boot remains untested.\nObserve physical marker for at most one minute, then return to TWRP.\n')
files = sorted(p for p in out.rglob('*') if p.is_file() and p != out / 'SHA256SUMS')
(out / 'SHA256SUMS').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+str(p.relative_to(out))+'\n' for p in files))
PY
(cd "$out" && sha256sum --check SHA256SUMS)
