#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actions-only paired copied/retained-initrd handoff; no kernel rebuild."""
from pathlib import Path
import os,json,hashlib,subprocess,zipfile,shutil,importlib.util,re,struct
assert os.environ.get('GITHUB_ACTIONS')=='true','All QEMU execution belongs to Actions'
root=Path(__file__).resolve().parents[2];os.chdir(root)
def run(args,**kwargs):return subprocess.run(args,check=True,**kwargs)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
out=root/'dist/on5xelte-service';out.mkdir(parents=True)
cache=json.loads((root/'experiments/on5xelte-service/compiled-cache.json').read_text());repo=os.environ['GITHUB_REPOSITORY']
meta=json.loads(subprocess.check_output(['gh','api',f'repos/{repo}/actions/artifacts/{cache["artifact_id"]}']));assert not meta['expired'] and meta['digest']==cache['artifact_digest'] and meta['workflow_run']['head_sha']==cache['source_commit']
archive=root/'artifacts/fastboot-baseline.zip';archive.parent.mkdir(exist_ok=True)
with archive.open('wb')as f:run(['gh','api',f'repos/{repo}/actions/artifacts/{cache["artifact_id"]}/zip'],stdout=f,timeout=900)
assert archive.stat().st_size==cache['artifact_bytes'] and 'sha256:'+sha(archive)==cache['artifact_digest']
saved=root/'artifacts/fastboot-baseline';saved.mkdir()
with zipfile.ZipFile(archive)as z:
 assert z.testzip()is None
 for name in z.namelist():assert (saved/name).resolve().is_relative_to(saved.resolve())
 z.extractall(saved)
for row in (saved/'SHA256SUMS').read_text().splitlines():
 digest,name=row.split(None,1);assert sha(saved/name)==digest,name
for name in ['storage.patch','touch.patch','restart.patch','usb-cmu.patch','buttons.patch','pmic-irq-fault.patch','binding-examples.patch']:
 assert (root/'experiments/on5xelte-usb-ssh'/name).read_bytes()==(saved/'kernel-input'/name).read_bytes(),name
assert (root/'experiments/on5xelte-smp-verbose/early-framebuffer.patch').read_bytes()==(saved/'kernel-input/early-framebuffer.patch').read_bytes()
run(['python3','scripts/ci/on5xelte-service-native.py','--out',str(out/'native')])
run(['python3','scripts/ci/on5xelte-fastboot-native.py','--dtb',str(saved/'phone-service/on5xelte-service.dtb'),'--out',str(out/'layout')])
spec=importlib.util.spec_from_file_location('F',root/'scripts/ci/on5xelte-service-qemu.py');F=importlib.util.module_from_spec(spec);spec.loader.exec_module(F)
results={}
for label,enabled in [('copied',False),('retained',True)]:
 mode=out/label;shutil.copytree(saved,mode)
 for stale in ['service-qemu']:
  if (mode/stale).exists():shutil.rmtree(mode/stale)
 shutil.copytree(out/'native',mode/'service-native',dirs_exist_ok=True)
 rd,proof=F.service_ramdisk((mode/'kernel-input/original-initramfs.cpio.gz').read_bytes(),mode/'apk',mode/'lab',mode/'service-native');(mode/'kernel-input/service-initramfs.cpio.gz').write_bytes(rd);F.save(mode/'service-rootfs.json',proof)
 configroot=mode/'service-loader-base'
 for file in [configroot/'loader.config',configroot/'qemu/loader.config']:
  text=file.read_text();text=re.sub(r'^CONFIG_ARM64_HANDOFF_TRACE=y$','# CONFIG_ARM64_HANDOFF_TRACE is not set',text,flags=re.M)
  text+='\nCONFIG_ARM64_BOOT_TIMING=y\n'+('CONFIG_ARM64_INITRD_IN_PLACE=y\n'if enabled else '# CONFIG_ARM64_INITRD_IN_PLACE is not set\n');file.write_text(text)
 F.handoff_gates(mode,saved,configroot)
 console=(mode/'service-qemu/console.txt').read_text();fields=dict(re.findall(r'^LOADER_([^=]+)=([0-9a-f]+)$',console,re.M));ticks=struct.unpack('>5Q',bytes.fromhex(fields['boot-timing-ticks']));hz=int(fields['boot-counter-hz'],16);incoming=int(fields['incoming-image-base'],16);initrd=int(fields['linux,initrd-start'],16)
 assert hz and all(ticks[i]<=ticks[i+1]for i in range(4)),(ticks,hz)
 syms={row[2]:int(row[0],16)for line in (mode/'service-qemu/loader-symbols.txt').read_text().splitlines()if len(row:=line.split())==3}
 expected=(incoming+syms['ramdisk']-syms['_image_start'])if enabled else 0x42000000
 assert initrd==expected,(hex(initrd),hex(expected))
 if enabled:assert syms['_ramdisk_reloc_skip']>0 and syms['_ramdisk_reloc_prefix']%16==0
 results[label]={'result':'PASS','Image_sha256':sha(mode/'kernel-input/Image'),'initrd_source':'incoming payload'if enabled else 'fixed copied buffer','retained_pages':enabled,'counter_hz':hz,'ticks':ticks,'QEMU_only_phase_ms':[(ticks[i+1]-ticks[i])*1000/hz for i in range(4)],'hardware_timing':'not inferred from emulation'}
assert results['copied']['Image_sha256']==results['retained']['Image_sha256']
F.save(out/'result.json',{'result':'PASS','source_commit':os.environ['GITHUB_SHA'],'kernel_rebuilt':False,'kernel_input':cache,'paired_handoff':results,'phone_actions':[]})
(out/'SHA256SUMS').write_text(''.join(f'{sha(p)}  {p.relative_to(out)}\n'for p in sorted(out.rglob('*'))if p.is_file()and p.name!='SHA256SUMS'))
print(json.dumps(results,indent=2))
