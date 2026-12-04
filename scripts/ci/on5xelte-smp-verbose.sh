#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd "$(dirname "$0")/../.."
project="$PWD"
out="$project/dist/on5xelte-smp-verbose"
build="$project/artifacts/on5xelte-smp-verbose"
base="$build/baseline"
mkdir -p "$out/kernel-input" "$out/qemu" "$base" blob
baseline=1d7035e9ce3249907a8a8aa27f7c662f3827437e
kernel=fe6ff8d5d675c01793b9f051d16055dd4aa75244
gh api "repos/$GITHUB_REPOSITORY/actions/runs/47295980490" > "$out/baseline-run.json"
python3 - "$out/baseline-run.json" <<'PY'
import json,sys
r=json.load(open(sys.argv[1]));assert r['head_sha']=='1d7035e9ce3249907a8a8aa27f7c662f3827437e' and r['status']=='completed' and r['conclusion']=='success'
PY
gh run download 47295980490 --repo "$GITHUB_REPOSITORY" --name "on5xelte-kernel-loader-$baseline" --dir "$base"
(cd "$base" && sha256sum --check SHA256SUMS)
git fetch --depth=1 origin "$baseline"
git diff --exit-code "$baseline" HEAD -- arch board soc main drivers lib include Makefile Kconfig configs devices/on5xelte/smoke.dts
cp "$base/kernel-input/initramfs.cpio.gz" "$out/kernel-input/original-initramfs.cpio.gz"
cp "$base/kernel-input/resolved.config" "$out/kernel-input/baseline.config"
cp "$base/on5xelte-smoke.dtb" "$out/baseline-phone.dtb"
cp "$base/on5xelte-smoke.dts" "$out/baseline-phone.dts"
cp "$base/loader.config" "$out/baseline-loader.config"
cp "$base/qemu/loader.config" "$out/baseline-qemu-loader.config"
cp experiments/on5xelte-smp-verbose/early-framebuffer.patch "$out/kernel-input/early-framebuffer.patch"
cp experiments/on5xelte-smp-verbose/config.fragment "$out/kernel-input/requested.fragment"
cp experiments/on5xelte-smp-verbose/verbose-init "$out/verbose-init"
if [[ "${FRESH_KERNEL:-0}" == 1 ]]; then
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
 assert line in actual,'Kconfig request failed '+line
for line in ['CONFIG_ON5XELTE_EARLYCON=y','CONFIG_ARCH_USE_MEMREMAP_PROT=y','CONFIG_FB_SIMPLE=y','CONFIG_FRAMEBUFFER_CONSOLE=y','CONFIG_LOGO_LINUX_CLUT224=y','CONFIG_SMP=y','CONFIG_NR_CPUS=4']:
 assert line in actual,line
assert '# CONFIG_FRAMEBUFFER_CONSOLE_DEFERRED_TAKEOVER is not set' in actual
old=set((out/'baseline.config').read_text().splitlines());(out/'config-diff.json').write_text(json.dumps({'added':sorted(actual-old),'removed':sorted(old-actual)},indent=2)+'\n')
PY
make -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- drivers/video/console/on5xelte_earlycon.o drivers/video/fbdev/simplefb.o | tee "$out/kernel-input/touched-build.txt"
make -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- -j"$(nproc)" Image > "$out/kernel-input/image-build.txt" 2>&1
cp "$build/linux/arch/arm64/boot/Image" "$out/kernel-input/Image"
cp "$build/linux/System.map" "$out/kernel-input/System.map"
cp "$build/linux/vmlinux" "$out/kernel-input/vmlinux"
make -s -C "$build/linux" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- kernelrelease > "$out/kernel-input/kernelrelease.txt"
aarch64-linux-gnu-objdump -d --disassemble=on5xelte_fb_setup "$build/linux/vmlinux" > "$out/kernel-input/setup-disassembly.txt"
{ aarch64-linux-gnu-gcc --version; qemu-system-aarch64 --version; gdb-multiarch --version; } > "$out/toolchain.txt"
cp "$build/linux/drivers/video/logo/logo_linux_clut224.c" "$out/kernel-input/logo_linux_clut224.c"
cp "$build/linux/lib/fonts/font_8x16.c" "$out/kernel-input/font_8x16.c"
  python3 - "$out/kernel-build-provenance.json" <<'PYPROV'
import json,os,sys
json.dump({'mode':'fresh compile','run_id':os.environ['GITHUB_RUN_ID'],'source_commit':os.environ['GITHUB_SHA']},open(sys.argv[1],'w'),indent=2)
PYPROV
else
  # Exact successful compile retained by the first runtime-fixture failure.
  # A patch/config change fails closed; dispatch fresh_kernel=true to rebuild.
  gh api "repos/$GITHUB_REPOSITORY/actions/runs/47313379098" > "$out/kernel-build-provenance.json"
  gh api "repos/$GITHUB_REPOSITORY/actions/runs/47313379098/artifacts" > "$build/reuse-artifacts.json"
  python3 - "$build" "$out" <<'PYREUSE'
from pathlib import Path
import json,sys,subprocess,hashlib,zipfile,shutil
build,out=map(Path,sys.argv[1:]);r=json.loads((out/'kernel-build-provenance.json').read_text())
assert r['head_sha']=='3e8ed1991d7b592d6104661c08c1e9e339db3d89' and r['status']=='completed'
a=[x for x in json.loads((build/'reuse-artifacts.json').read_text())['artifacts'] if x['id']==15828759324];assert len(a)==1;a=a[0]
assert a['digest']=='sha256:0dbf137218d9e6cf0c982c6a0e335eb3a676c60690c0759005035a7b7f1bc4eb'
z=build/'compiled-kernel.zip'
with z.open('wb') as f:subprocess.run(['gh','api','repos/'+r['repository']['full_name']+'/actions/artifacts/15828759324/zip'],check=True,stdout=f,timeout=120)
assert z.stat().st_size==a['size_in_bytes'] and 'sha256:'+hashlib.sha256(z.read_bytes()).hexdigest()==a['digest']
src=build/'compiled-kernel';src.mkdir()
with zipfile.ZipFile(z) as f:
 assert f.testzip() is None
 for n in f.namelist():assert (src/n).resolve().is_relative_to(src.resolve())
 f.extractall(src)
for name in ['early-framebuffer.patch','requested.fragment','baseline.config']:
 assert (src/'kernel-input'/name).read_bytes()==(out/'kernel-input'/name).read_bytes(),'Rebuild required: '+name
image=(src/'kernel-input/Image').read_bytes();assert hashlib.sha256(image).hexdigest()=='9b7e7e37818251bc050e930903395a46092c11f1c759fb1cc5581b54240b5987'
for p in (src/'kernel-input').iterdir():
 if p.is_file():shutil.copyfile(p,out/'kernel-input'/p.name)
shutil.copyfile(src/'toolchain.txt',out/'kernel-build-toolchain.txt')
r={'mode':'reuse identical compiled kernel, runtime tests rerun','run_id':47313379098,'source_commit':r['head_sha'],'artifact_id':a['id'],'artifact_digest':a['digest'],'Image_sha256':hashlib.sha256(image).hexdigest()}
(out/'kernel-build-provenance.json').write_text(json.dumps(r,indent=2)+'\n')
PYREUSE
  { aarch64-linux-gnu-gcc --version; qemu-system-aarch64 --version; gdb-multiarch --version; } > "$out/toolchain.txt"
fi
python3 scripts/ci/on5xelte-smp-verbose-qemu.py --out "$out" --base "$base"
