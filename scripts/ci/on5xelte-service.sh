#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
if [[ "${FAST_BOOT:-0}" == 1 ]]; then
  exec python3 "$(dirname "$0")/on5xelte-fastboot.py"
fi
if [[ "${FRESH_KERNEL:-0}" != 1 ]]; then
  exec python3 "$(dirname "$0")/on5xelte-service-continue.py"
fi
cd "$(dirname "$0")/../.."
project="$PWD"
out="$project/dist/on5xelte-service"
build="$project/artifacts/on5xelte-service"
base="$build/baseline"
mkdir -p "$out/kernel-input" "$out/qemu" "$base" blob
baseline=e5faec8f5915f24c1464ba9540ee9c86bc7cb6b8
kernel=fe6ff8d5d675c01793b9f051d16055dd4aa75244
gh api "repos/$GITHUB_REPOSITORY/actions/runs/47537297206" > "$out/baseline-run.json"
python3 - "$out/baseline-run.json" <<'PY'
import json,sys
r=json.load(open(sys.argv[1]));assert r['head_sha']=='e5faec8f5915f24c1464ba9540ee9c86bc7cb6b8' and r['status']=='completed' and r['conclusion']=='success'
PY
gh run download 47537297206 --repo "$GITHUB_REPOSITORY" --name "on5xelte-usb-ssh-$baseline" --dir "$base"
(cd "$base" && sha256sum --check SHA256SUMS)
git fetch --depth=1 origin "$baseline"
# Only the opt-in display path changes in bare validloader. All peripheral
# source patches and the board handoff remain pinned to the accepted HS200.
# The accepted retained-initrd bare loader is newer than the peripheral/kernel
# artifact baseline. Preserve that independently qualified startup path.
accepted_loader=9c93265a9d1bd5a64e08819023e7f79ba30b40e7
git fetch --depth=1 origin "$accepted_loader"
git diff --exit-code "$accepted_loader" HEAD -- arch soc main drivers board/samsung Makefile Kconfig configs devices/on5xelte/smoke.dts
python3 scripts/ci/on5xelte-service-native.py --out "$out/service-native"
cp "$base/kernel-input/original-initramfs.cpio.gz" "$out/kernel-input/original-initramfs.cpio.gz"
cp "$base/kernel-input/resolved.config" "$out/kernel-input/baseline.config"
cp "$base/phone-smp4/on5xelte-smoke.dtb" "$out/baseline-phone.dtb"
cp "$base/phone-smp4/on5xelte-smoke.dts" "$out/baseline-phone.dts"
cp "$base/baseline-loader.config" "$out/baseline-loader.config"
cp "$base/baseline-qemu-loader.config" "$out/baseline-qemu-loader.config"
cp experiments/on5xelte-smp-verbose/early-framebuffer.patch "$out/kernel-input/early-framebuffer.patch"
python3 - "$out/kernel-input/requested.fragment" <<'PYFRAGMENT'
import re,sys
from pathlib import Path
selected={}
for name in ['on5xelte-smp-verbose','on5xelte-usb-ssh','on5xelte-service']:
 for line in (Path('experiments')/name/'config.fragment').read_text().splitlines():
  m=re.match(r'(?:# )?(CONFIG_\w+)(?:=| is not set)',line)
  if m:selected[m[1]]=line
Path(sys.argv[1]).write_text('\n'.join(selected.values())+'\n')
PYFRAGMENT
cp experiments/on5xelte-usb-ssh/{usb-cmu.patch,buttons.patch,pmic-irq-fault.patch,binding-examples.patch,touch.patch,restart.patch,storage.patch,storage-source-lock.json,restart-source-lock.json,touch-source-lock.json,source-lock.json,apk-lock.json} "$out/kernel-input/"

cp experiments/on5xelte-smp-verbose/verbose-init "$out/verbose-init"
git init "$build/linux"
git -C "$build/linux" remote add origin https://github.com/torvalds/linux.git
git -C "$build/linux" fetch --depth=1 origin refs/tags/v7.4-rc5
[[ "$(git -C "$build/linux" rev-parse FETCH_HEAD)" == c8cbaa094f4f7cc4e4d5a1e3ea7be5dfb362dcbb ]]
git -C "$build/linux" checkout --detach FETCH_HEAD
[[ "$(git -C "$build/linux" rev-parse HEAD)" == "$kernel" ]]
[[ "$(git -C "$build/linux" hash-object drivers/video/console/Kconfig)" == 9f81af3506daa979fe21cd00a0cb8a0d2386472c ]]
[[ "$(git -C "$build/linux" hash-object drivers/video/console/Makefile)" == f1000605210c450a70cde2958b85e72393a4c7a6 ]]
[[ "$(git -C "$build/linux" hash-object drivers/video/fbdev/simplefb.c)" == 75284ebbe333f6a3708a90da7411b8821979f0f1 ]]
git -C "$build/linux" apply --check --whitespace=error-all "$out/kernel-input/early-framebuffer.patch"
git -C "$build/linux" apply "$out/kernel-input/early-framebuffer.patch"
for patch in usb-cmu buttons pmic-irq-fault binding-examples touch restart storage; do
 git -C "$build/linux" apply --check --whitespace=error-all "$out/kernel-input/$patch.patch"
 git -C "$build/linux" apply "$out/kernel-input/$patch.patch"
done
cp "$build/linux/drivers/mmc/host/dw_mmc-exynos.c" "$out/kernel-input/storage-driver.c"
cp "$build/linux/drivers/mmc/host/dw_mmc.c" "$out/kernel-input/storage-core.c"
cp "$build/linux/drivers/mmc/host/dw_mmc-exynos.h" "$out/kernel-input/storage-driver.h"
cp "$build/linux/Documentation/devicetree/bindings/mmc/samsung,exynos-dw-mshc.yaml" "$out/kernel-input/storage-binding.yaml"
python3 scripts/ci/on5xelte-usb-storage-smu-test.py --source "$out/kernel-input/storage-driver.c" --header "$out/kernel-input/storage-driver.h" --binding "$out/kernel-input/storage-binding.yaml" --out "$out/storage-smu"
python3 scripts/ci/on5xelte-usb-storage-timeout-test.py --source "$out/kernel-input/storage-driver.c" --core-source "$out/kernel-input/storage-core.c" --out "$out/storage-timeout"
python3 scripts/ci/on5xelte-usb-storage-hs200-test.py --source "$out/kernel-input/storage-driver.c" --header "$out/kernel-input/storage-driver.h" --out "$out/storage-hs200"
python3 scripts/ci/on5xelte-usb-touch-format-test.py --source "$build/linux/drivers/input/rmi4/rmi_f12.c" --out "$out/touch-format"
python3 scripts/ci/on5xelte-usb-restart-test.py --source "$build/linux/drivers/power/reset/on5xelte-reboot.c" --out "$out/restart-format"
cp "$out/kernel-input/baseline.config" "$build/linux/.config"
cat "$out/kernel-input/requested.fragment" >> "$build/linux/.config"
make -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- olddefconfig
cp "$build/linux/.config" "$out/kernel-input/resolved.config"
python3 - "$build/linux" "$out/kernel-input" <<'PY'
from pathlib import Path
import re,sys,json
linux=Path(sys.argv[1]);out=Path(sys.argv[2]);defined=set()
for p in linux.rglob('Kconfig*'):
 if p.is_file():defined.update(re.findall(r'^\s*(?:menuconfig|config)\s+(\w+)',p.read_text(errors='replace'),re.M))
actual=set((out/'resolved.config').read_text().splitlines())
for line in (out/'requested.fragment').read_text().splitlines():
 m=re.match(r'(?:# )?CONFIG_(\w+)',line)
 if not m:continue
 assert m[1] in defined,'Undefined symbol '+m[1]
 if line.startswith('# CONFIG_'):
  assert not any(x.startswith('CONFIG_'+m[1]+'=') and x!='CONFIG_'+m[1]+'=n' for x in actual),'Disabled Kconfig request failed '+line
 else:assert line in actual,'Kconfig request failed '+line
for line in ['CONFIG_FB_SIMPLE=y','CONFIG_FB_DEVICE=y','CONFIG_SMP=y','CONFIG_NR_CPUS=4','CONFIG_HOTPLUG_CPU=y','CONFIG_KEXEC_FILE=y','CONFIG_USB_CONFIGFS_F_FS=y','CONFIG_EXT4_FS=y']:
 assert line in actual,line
for symbol in ['CONFIG_ON5XELTE_EARLYCON','CONFIG_FRAMEBUFFER_CONSOLE','CONFIG_LOGO']:
 assert symbol+'=y' not in actual and symbol+'=m' not in actual,symbol
old=set((out/'baseline.config').read_text().splitlines());(out/'config-diff.json').write_text(json.dumps({'added':sorted(actual-old),'removed':sorted(old-actual)},indent=2)+'\n')
PY
schemas='clock/samsung,exynos7570-cmu.yaml:usb/samsung,exynos-dwc3.yaml:phy/samsung,usb3-drd-phy.yaml:soc/samsung/exynos-pmu.yaml:pinctrl/samsung,pinctrl.yaml:pinctrl/samsung,pinctrl-wakeup-interrupt.yaml:soc/samsung/samsung,exynos7570-speedy.yaml:regulator/samsung,s2mpu06-pmic.yaml:i2c/samsung,s3c2410-i2c.yaml:input/syna,rmi4.yaml:power/reset/syscon-reboot.yaml:mmc/samsung,exynos-dw-mshc.yaml'
make -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- DT_SCHEMA_FILES="$schemas" dt_binding_check > "$out/kernel-input/binding-check.txt" 2>&1
if grep -E 'Warning \(|from schema \$id:|Error:|error:' "$out/kernel-input/binding-check.txt"; then
  echo 'Binding validation reported diagnostics' >&2
  exit 1
fi
cp "$build/linux/Documentation/devicetree/bindings/processed-schema.json" "$out/kernel-input/processed-schema.json"
make -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- drivers/video/fbdev/simplefb.o drivers/video/fbdev/core/fbmem.o drivers/clk/samsung/clk-exynos7570.o drivers/usb/dwc3/dwc3-exynos.o drivers/phy/samsung/phy-exynos5-usbdrd.o drivers/pinctrl/samsung/pinctrl-exynos-arm64.o drivers/pinctrl/samsung/pinctrl-samsung.o drivers/soc/samsung/exynos-speedy.o drivers/mfd/s2mpu06.o drivers/input/misc/s2mpu06-pwrkey.o drivers/input/keyboard/gpio_keys.o drivers/i2c/busses/i2c-s3c2410.o drivers/input/rmi4/rmi_bus.o drivers/input/rmi4/rmi_driver.o drivers/input/rmi4/rmi_f01.o drivers/input/rmi4/rmi_2d_sensor.o drivers/input/rmi4/rmi_f11.o drivers/input/rmi4/rmi_f12.o drivers/input/rmi4/rmi_i2c.o drivers/power/reset/on5xelte-reboot.o drivers/mmc/host/dw_mmc.o drivers/mmc/host/dw_mmc-exynos.o drivers/mmc/core/block.o 2>&1 | tee "$out/kernel-input/touched-build.txt"
make -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)" Image > "$out/kernel-input/image-build.txt" 2>&1
cp "$build/linux/arch/arm64/boot/Image" "$out/kernel-input/Image"
cp "$build/linux/System.map" "$out/kernel-input/System.map"
cp "$build/linux/vmlinux" "$out/kernel-input/vmlinux"
make -s -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- kernelrelease > "$out/kernel-input/kernelrelease.txt"
aarch64-linux-gnu-objdump -d --disassemble=machine_kexec_prepare "$build/linux/vmlinux" > "$out/kernel-input/kexec-prepare-disassembly.txt"
{ aarch64-linux-gnu-gcc --version; qemu-system-aarch64 --version; gdb-multiarch --version; } > "$out/toolchain.txt"
cp "$build/linux/lib/fonts/font_8x16.c" "$out/kernel-input/font_8x16.c"
  python3 - "$out/kernel-build-provenance.json" <<'PYPROV'
import json,os,sys
json.dump({'mode':'fresh compile','run_id':os.environ['GITHUB_RUN_ID'],'source_commit':os.environ['GITHUB_SHA']},open(sys.argv[1],'w'),indent=2)
PYPROV
python3 scripts/ci/on5xelte-service-qemu.py --out "$out" --base "$base" --linux "$build/linux"
