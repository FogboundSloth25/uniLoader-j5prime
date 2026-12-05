#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Resume uncompleted handoff gates; never rebuild a qualified Image."""
from pathlib import Path
import hashlib,importlib.util,json,os,shutil,subprocess,zipfile
ROOT=Path(__file__).resolve().parents[2]
sha=lambda b:hashlib.sha256(b).hexdigest()
def run(argv,**kw):return subprocess.run(argv,check=True,**kw)
def main():
 assert os.environ.get('GITHUB_ACTIONS')=='true','All QEMU execution belongs to Actions'
 os.chdir(ROOT);e=ROOT/'experiments/on5xelte-service';cache=json.loads((e/'compiled-cache.json').read_text());repo=os.environ['GITHUB_REPOSITORY']
 build=ROOT/'artifacts/on5xelte-service-resume';build.mkdir(parents=True,exist_ok=True)
 run_meta=json.loads(subprocess.check_output(['gh','api',f'repos/{repo}/actions/runs/{cache["run"]}']));assert run_meta['head_sha']==cache['source_commit'] and run_meta['status']=='completed'
 meta=json.loads(subprocess.check_output(['gh','api',f'repos/{repo}/actions/artifacts/{cache["artifact_id"]}']));assert not meta['expired'] and meta['digest']==cache['artifact_digest'] and meta['size_in_bytes']==cache['artifact_bytes'];assert meta['workflow_run']['head_sha']==cache['source_commit'] and meta['workflow_run']['id']==cache['run']
 archive=build/'finished-compile.zip'
 with archive.open('wb') as f:run(['gh','api',f'repos/{repo}/actions/artifacts/{cache["artifact_id"]}/zip'],stdout=f,timeout=1200)
 assert archive.stat().st_size==cache['artifact_bytes'] and 'sha256:'+sha(archive.read_bytes())==cache['artifact_digest']
 saved=build/'saved';saved.mkdir()
 with zipfile.ZipFile(archive) as z:
  assert z.testzip() is None
  for name in z.namelist():assert (saved/name).resolve().is_relative_to(saved.resolve()),name
  z.extractall(saved)
 for row in (saved/'SHA256SUMS').read_text().splitlines():
  digest,name=row.split(None,1);assert (saved/name).is_file() and sha((saved/name).read_bytes())==digest,name
 for name in ['usb-ssh/result.json','service-native/provenance.json','storage-hs200/provenance.json','storage-timeout/provenance.json','storage-smu/provenance.json']:
  proof=json.loads((saved/name).read_text());assert proof['result']=='PASS',name
 native=json.loads((saved/'service-native/provenance.json').read_text());assert native['ARM64'].startswith('PASS') and native['ASan_UBSan'].startswith('PASS')
 for name,digest in native['sources'].items():assert sha((ROOT/name).read_bytes())==digest,name
 for name in ['storage.patch','touch.patch','restart.patch','usb-cmu.patch','buttons.patch','pmic-irq-fault.patch','binding-examples.patch']:
  assert (ROOT/'experiments/on5xelte-usb-ssh'/name).read_bytes()==(saved/'kernel-input'/name).read_bytes(),name
 assert (ROOT/'experiments/on5xelte-smp-verbose/early-framebuffer.patch').read_bytes()==(saved/'kernel-input/early-framebuffer.patch').read_bytes()
 run(['git','fetch','--depth=1','origin',cache['source_commit']])
 run(['git','diff','--exit-code',cache['source_commit'],'HEAD','--','arch','board','soc','main','drivers','lib','include','Makefile','Kconfig','configs','devices','experiments/on5xelte-service/config.fragment','experiments/on5xelte-service/service-init','experiments/on5xelte-service/validloader-service.c','experiments/on5xelte-service/validloader-kexec.c','experiments/on5xelte-smp-verbose/config.fragment','experiments/on5xelte-usb-ssh/config.fragment'])
 out=ROOT/'dist/on5xelte-service';shutil.copytree(saved,out,dirs_exist_ok=True)
 if (out/'service-qemu').exists():(out/'service-qemu').rename(out/f'previous-service-qemu-{cache["run"]}')
 (out/'inherited-validation.json').write_text(json.dumps({'compiled_inputs':cache,'current_source':os.environ['GITHUB_SHA'],'not_repeated':cache['completed'],'remaining':cache['remaining'],'fix':'Observer records emitted without info-level printk interleaving; kernel/Image/phone service inputs unchanged'},indent=2)+'\n')
 path=ROOT/'scripts/ci/on5xelte-service-qemu.py';spec=importlib.util.spec_from_file_location('service_resume',path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
 m.handoff_gates(out,saved,out/'service-loader-base')
if __name__=='__main__':main()
