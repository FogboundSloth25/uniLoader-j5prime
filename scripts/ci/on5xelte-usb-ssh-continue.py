#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Reuse completed compile/eight-control gates; continue SSH and phone DT gates."""
from pathlib import Path
import hashlib,json,os,shutil,subprocess,zipfile,re
ROOT=Path(__file__).resolve().parents[2]
sha=lambda b:hashlib.sha256(b).hexdigest()
def run(a,**kw):return subprocess.run(a,check=True,**kw)
def main():
 os.chdir(ROOT);e=ROOT/'experiments/on5xelte-usb-ssh';cache=json.loads((e/'compiled-cache.json').read_text());repo=os.environ['GITHUB_REPOSITORY'];build=ROOT/'artifacts/on5xelte-usb-ssh';build.mkdir(parents=True,exist_ok=True);out=ROOT/'dist/on5xelte-usb-ssh';out.mkdir(parents=True,exist_ok=True)
 old=json.loads(subprocess.check_output(['gh','api',f'repos/{repo}/actions/runs/{cache["run"]}']));assert old['head_sha']==cache['source_commit'] and old['status']=='completed'
 metadata=json.loads(subprocess.check_output(['gh','api',f'repos/{repo}/actions/runs/{cache["run"]}/artifacts']));a=next(x for x in metadata['artifacts']if x['id']==cache['artifact_id']);assert not a['expired'] and a['digest']==cache['artifact_digest'] and a['size_in_bytes']==cache['artifact_bytes'];z=build/'completed-kernel.zip'
 with z.open('wb') as f:run(['gh','api',f'repos/{repo}/actions/artifacts/{a["id"]}/zip'],stdout=f,timeout=180)
 assert z.stat().st_size==a['size_in_bytes'] and 'sha256:'+sha(z.read_bytes())==a['digest'];saved=build/'completed-kernel';saved.mkdir()
 with zipfile.ZipFile(z) as f:
  assert f.testzip() is None
  for name in f.namelist():assert (saved/name).resolve().is_relative_to(saved.resolve())
  f.extractall(saved)
 for line in (saved/'SHA256SUMS').read_text().splitlines():
  digest,name=line.split(None,1);p=saved/name;assert p.is_file() and sha(p.read_bytes())==digest,name
 assert sha((saved/'kernel-input/Image').read_bytes())==cache['Image_sha256']
 result=json.loads((saved/'result.json').read_text());assert result['result']=='PASS' and len(result['cases'])==8 and all(x['result']=='PASS'for x in result['cases'].values())
 for name in ['usb-cmu.patch','buttons.patch','pmic-irq-fault.patch','touch.patch','restart.patch','storage.patch']:assert (e/name).read_bytes()==(saved/'kernel-input'/name).read_bytes(),'Kernel source changed; dispatch fresh_kernel=true: '+name
 assert (ROOT/'experiments/on5xelte-smp-verbose/early-framebuffer.patch').read_bytes()==(saved/'kernel-input/early-framebuffer.patch').read_bytes()
 selected={}
 for name in ['on5xelte-smp-verbose','on5xelte-usb-ssh']:
  for line in (ROOT/'experiments'/name/'config.fragment').read_text().splitlines():
   m=re.match(r'(?:# )?(CONFIG_\w+)(?:=| is not set)',line)
   if m:selected[m[1]]=line
 assert ('\n'.join(selected.values())+'\n').encode()==(saved/'kernel-input/requested.fragment').read_bytes(),'Config changed; dispatch fresh_kernel=true'
 run(['git','fetch','--depth=1','origin',cache['source_commit']]);run(['git','diff','--exit-code',cache['source_commit'],'HEAD','--','arch','board','soc','main','drivers','lib','include','Makefile','Kconfig','configs','devices/on5xelte/smoke.dts','scripts/ci/on5xelte-smp-verbose.sh','scripts/ci/on5xelte-smp-verbose-qemu.py','scripts/ci/on5xelte-smp-verbose-gdb.py','scripts/ci/on5xelte-framebuffer-audit.py','scripts/ci/on5xelte-mmu-on-stamp-qemu.py','experiments/on5xelte-smp-verbose'])
 current_schema=(out/'schema-versions.txt').read_bytes() if (out/'schema-versions.txt').exists() else b''
 # Preserve the original failed runtime logs too; only the uncompleted SSH
 # experiment is rerun. No Image/touched-object/eight-case rerun occurs.
 for p in saved.iterdir():
  dest=out/p.name
  if p.is_dir():shutil.copytree(p,dest,dirs_exist_ok=True)
  else:shutil.copyfile(p,dest)
 # Board-profile metadata may change without a compiled-source change.
 # Retain the exact source ledger while exporting the current DT contract.
 current_lock=json.loads((e/'storage-source-lock.json').read_text())
 inherited_lock=json.loads((saved/'kernel-input/storage-source-lock.json').read_text())
 assert current_lock['sources']==inherited_lock['sources'],'Source ledger changed; require explicit compile/provenance review'
 shutil.copyfile(e/'storage-source-lock.json',out/'kernel-input/storage-source-lock.json')
 if current_schema:(out/'schema-versions-current.txt').write_bytes(current_schema)
 (out/'runtime-toolchain.txt').write_text(subprocess.check_output(['aarch64-linux-gnu-gcc','--version'],text=True)+subprocess.check_output(['qemu-system-aarch64','--version'],text=True))
 if (out/'usb-ssh').exists():(out/'usb-ssh').rename(out/f'previous-usb-ssh-failure-{cache["run"]}')
 for name in ['phone-usb-ssh','phone-usb-ssh-volume','phone-usb-ssh-keys','phone-usb-ssh-touch','phone-usb-ssh-storage']:
  if (out/name).exists():(out/name).rename(out/f'previous-{name}-{cache["run"]}')
 (out/'inherited-validation.json').write_text(json.dumps({'completed_kernel_and_SMP_gates':cache,'new_run':os.environ['GITHUB_RUN_ID'],'new_source':os.environ['GITHUB_SHA'],'not_repeated':['kernel compile','touched objects','eight passed SMP/framebuffer controls'],'remaining':['strict corrected binding examples','SSH PTY/transfers/reconnect/isolation/missing-key','three phone DT validations']},indent=2)+'\n')
 base=build/'baseline';(base/'kernel-input').mkdir(parents=True);(base/'qemu').mkdir();shutil.copyfile(out/'kernel-input/original-initramfs.cpio.gz',base/'kernel-input/initramfs.cpio.gz');shutil.copyfile(out/'baseline-loader.config',base/'loader.config');shutil.copyfile(out/'baseline-qemu-loader.config',base/'qemu/loader.config')
 schema=saved/'kernel-input/processed-schema.json';schema_origin=cache
 if not schema.exists() and cache.get('schema_source'):
  # An older fully pinned ZIP carries the identical binding database. The
  # latest fresh compile omitted copying it, so reuse it without a schema build.
  sc=cache['schema_source'];metadata=json.loads(subprocess.check_output(['gh','api',f'repos/{repo}/actions/artifacts/{sc["artifact_id"]}']));assert metadata['digest']==sc['artifact_digest'] and metadata['size_in_bytes']==sc['artifact_bytes'] and not metadata['expired'];assert metadata['workflow_run']['id']==sc['run'] and metadata['workflow_run']['head_sha']==sc['source_commit']
  archive=build/'completed-schema.zip'
  with archive.open('wb') as f:run(['gh','api',f'repos/{repo}/actions/artifacts/{sc["artifact_id"]}/zip'],stdout=f,timeout=180)
  assert archive.stat().st_size==sc['artifact_bytes'] and 'sha256:'+sha(archive.read_bytes())==sc['artifact_digest']
  with zipfile.ZipFile(archive) as z:
   assert z.testzip() is None
   for patch in ['early-framebuffer.patch','usb-cmu.patch','buttons.patch','pmic-irq-fault.patch','binding-examples.patch','touch.patch','restart.patch','storage.patch']:assert z.read('kernel-input/'+patch)==(saved/'kernel-input'/patch).read_bytes(),patch
   data=z.read('kernel-input/processed-schema.json');assert sha(data)==sc['processed_schema_sha256']
  schema=build/'completed-schema.json';schema.write_bytes(data);schema_origin=sc;shutil.copyfile(schema,out/'kernel-input/processed-schema.json')
 if schema.exists() and (saved/'kernel-input/binding-examples.patch').read_bytes()==(e/'binding-examples.patch').read_bytes():
  # Reuse the already-passed corrected schema gate. Only DT compiler headers
  # and its checked schema database are needed; no Image or schema rerun.
  linux=build/'dt-context';shutil.copytree(e/'dt-context',linux,symlinks=True)
  for row in json.loads((e/'dt-context-lock.json').read_text()):
   path=linux/row['path'];data=str(path.readlink()).encode() if row['type']=='symlink' else path.read_bytes();assert sha(data)==row['sha256'],row['path']
  target=linux/'Documentation/devicetree/bindings/processed-schema.json';target.parent.mkdir(parents=True);shutil.copyfile(schema,target)
  (out/'inherited-binding-validation.json').write_text(json.dumps({'run':schema_origin['run'],'artifact_digest':schema_origin['artifact_digest'],'processed_schema_sha256':sha(schema.read_bytes()),'headers':'exact source-pinned standalone DT context; not a kernel source/build substitution'},indent=2)+'\n')
 else:
  linux=build/'linux';run(['git','init',str(linux)]);run(['git','-C',str(linux),'remote','add','origin','https://github.com/torvalds/linux.git']);run(['git','-C',str(linux),'fetch','--depth=1','origin','refs/tags/v7.4-rc5']);assert subprocess.check_output(['git','-C',str(linux),'rev-parse','FETCH_HEAD'],text=True).strip()=='c8cbaa094f4f7cc4e4d5a1e3ea7be5dfb362dcbb';run(['git','-C',str(linux),'checkout','--detach','FETCH_HEAD']);assert subprocess.check_output(['git','-C',str(linux),'rev-parse','HEAD'],text=True).strip()=='fe6ff8d5d675c01793b9f051d16055dd4aa75244'
  for patch in [ROOT/'experiments/on5xelte-smp-verbose/early-framebuffer.patch',e/'usb-cmu.patch',e/'buttons.patch',e/'pmic-irq-fault.patch',e/'binding-examples.patch',e/'touch.patch',e/'restart.patch',e/'storage.patch']:
   run(['git','-C',str(linux),'apply','--check','--whitespace=error-all',str(patch)]);run(['git','-C',str(linux),'apply',str(patch)])
  # This new patch may change binding examples only, never compiled sources.
  names=subprocess.check_output(['git','apply','--numstat',str(e/'binding-examples.patch')],text=True).splitlines();assert names and all(x.split('\t')[2].endswith('.yaml')for x in names)
  shutil.copyfile(e/'binding-examples.patch',out/'kernel-input/binding-examples.patch')
  schemas='clock/samsung,exynos7570-cmu.yaml:usb/samsung,exynos-dwc3.yaml:phy/samsung,usb3-drd-phy.yaml:soc/samsung/exynos-pmu.yaml:pinctrl/samsung,pinctrl.yaml:pinctrl/samsung,pinctrl-wakeup-interrupt.yaml:soc/samsung/samsung,exynos7570-speedy.yaml:regulator/samsung,s2mpu06-pmic.yaml:i2c/samsung,s3c2410-i2c.yaml:input/syna,rmi4.yaml:power/reset/syscon-reboot.yaml:mmc/samsung,exynos-dw-mshc.yaml'
  with (out/'kernel-input/corrected-binding-check.txt').open('wb') as f:run(['make','-C',str(linux),'ARCH=arm64','CROSS_COMPILE=aarch64-linux-gnu-','DT_SCHEMA_FILES='+schemas,'dt_binding_check'],stdout=f,stderr=subprocess.STDOUT)
  text=(out/'kernel-input/corrected-binding-check.txt').read_text();assert not any(t in text for t in ['Warning (','from schema $id:','Error:','error:']),text[-6000:]
  shutil.copyfile(linux/'Documentation/devicetree/bindings/processed-schema.json',out/'kernel-input/processed-schema.json')
 run(['python3','scripts/ci/on5xelte-usb-ssh-qemu.py','--out',str(out),'--base',str(base),'--linux',str(linux)])
if __name__=='__main__':main()
