#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Privately authorize a CI-qualified USB SSH template and assemble BOOT only."""
from pathlib import Path
import argparse,gzip,hashlib,importlib.util,json,os,struct,subprocess,tarfile,tempfile
ROOT=Path(__file__).resolve().parents[1]
sha=lambda b:hashlib.sha256(b).hexdigest()
def module(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
S=module('smp',ROOT/'scripts/ci/on5xelte-smp-verbose-qemu.py');R=module('usbroot',ROOT/'scripts/ci/on5xelte-usb-rootfs.py');B=module('legacy',ROOT/'scripts/package-on5xelte-diagnostic.py')
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--ci-dir',type=Path,required=True);p.add_argument('--stage',choices=['usb','volume','keys','touch','storage'],required=True);p.add_argument('--reference',type=Path,required=True);p.add_argument('--reference-sha256',required=True);p.add_argument('--authorized-key',type=Path,required=True);p.add_argument('--output-dir',type=Path,required=True);a=p.parse_args();ci=a.ci_dir.resolve();stage=ci/('phone-usb-ssh'+{'usb':'','volume':'-volume','keys':'-keys','touch':'-touch','storage':'-storage'}[a.stage]);verified=set()
 for line in (ci/'SHA256SUMS').read_text().splitlines():
  digest,name=line.split(None,1);name=name.lstrip('* ');f=(ci/name).resolve();assert f.is_relative_to(ci) and f.is_file() and sha(f.read_bytes())==digest,name;verified.add(name)
 for name in ['usb-ssh/result.json','result.json',str(stage.relative_to(ci)/'manifest.json')]:assert name in verified,name
 for path in [ci/'result.json',ci/'usb-ssh/result.json']:assert json.loads(path.read_text())['result']=='PASS'
 manifest=json.loads((stage/'manifest.json').read_text());assert manifest['target']=='SM-G570F/on5xelte' and manifest['purpose']=='linux-usb-ssh-ecm-v1' and manifest['network_or_SSH'] is True and manifest['authorization_present'] is False
 assert manifest['qemu_usb_ssh'].startswith('PASS:') and manifest['qemu_smp_verbose'].startswith('PASS:')
 if a.stage=='storage':assert manifest['kernel_input']['eMMC_node_enabled'] and json.loads((ci/'storage-DT-gate.json').read_text())['result']=='PASS'
 commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip();assert commit==manifest['loader_commit'],'Checkout must match tested CI source'
 for name in ['usb-cmu.patch','buttons.patch','pmic-irq-fault.patch','binding-examples.patch','touch.patch','restart.patch','storage.patch']:
  assert (ci/'kernel-input'/name).read_bytes()==(R.EXPERIMENT/name).read_bytes(),'Kernel source changed: '+name
 for source in ['usb-ssh-init','validloader-usb-ssh','validloader-find-udc','validloader-supervise']:
  _,_,entries=R.records((stage/'kernel-input/initramfs.cpio.gz').read_bytes());name='usb-ssh-init' if source=='usb-ssh-init' else 'usr/sbin/'+source;assert entries[name]['data']==(R.EXPERIMENT/source).read_bytes()
 loader=(stage/'uniLoader.bin').read_bytes();assert sha(loader)==manifest['raw_loader_sha256']
 for name,row in manifest['embedded_payloads'].items():assert sha(loader[row['offset']:row['offset']+row['bytes']])==row['sha256'],name
 image=(ci/'kernel-input/Image').read_bytes();dtb=(stage/'on5xelte-smoke.dtb').read_bytes();assert sha(image)==manifest['embedded_payloads']['kernel']['sha256'] and sha(dtb)==manifest['embedded_payloads']['dtb']['sha256']
 original=(ci/'kernel-input/original-initramfs.cpio.gz').read_bytes();neutral,neutral_proof=R.build(original,ci/'apk',lab_dir=ci/'lab');qualified_neutral=(stage/'kernel-input/initramfs.cpio.gz').read_bytes();assert gzip.decompress(neutral)==gzip.decompress(qualified_neutral),'Neutral CPIO differs from qualified CI payload';neutral=qualified_neutral
 authorized=R.public_key(a.authorized_key.read_bytes());ramdisk,proof=R.build(original,ci/'apk',authorized,lab_dir=ci/'lab');_,_,old=R.records(neutral);_,_,new=R.records(ramdisk);assert set(new)-set(old)=={'root/.ssh','root/.ssh/authorized_keys'} and all(new[n]['raw']==v['raw'] for n,v in old.items())
 reference=a.reference.read_bytes();assert sha(reference)==a.reference_sha256;header,parts=B.unpack(reference)
 out=a.output_dir.resolve();out.mkdir(parents=True,exist_ok=False);(out/'on5xelte-smoke.dtb').write_bytes(dtb);(out/'initramfs.cpio.gz').write_bytes(ramdisk)
 (ROOT/'artifacts').mkdir(exist_ok=True)
 with tempfile.TemporaryDirectory(prefix='usb-package-',dir=ROOT/'artifacts') as tmp:
  base=Path(tmp);(base/'loader.config').write_bytes((ci/'baseline-loader.config').read_bytes());identity=S.loader(out,image,dtb,ramdisk,base,phone=True)
 raw=(out/'uniLoader.bin').read_bytes();assert raw[56:60]==b'ARM\x64' and struct.unpack_from('<Q',raw,8)[0]==0x80000
 parts=[raw,*parts[1:]];header=bytearray(header);struct.pack_into('<I',header,8,len(raw));header[576:608]=B.digest(parts)+bytes(12);boot=bytes(header)
 for part in parts:boot+=part+bytes(-len(part)%2048)
 boot+=b'SEANDROIDENFORCE';assert len(boot)<33554432-4096;_,check=B.unpack(boot);assert check==parts
 (out/'boot.img').write_bytes(boot)
 with tarfile.open(out/'on5xelte-usb-ssh.tar','w',format=tarfile.USTAR_FORMAT) as tar:tar.add(out/'boot.img',arcname='boot.img')
 with tarfile.open(out/'on5xelte-usb-ssh.tar') as tar:assert tar.getnames()==['boot.img'] and tar.extractfile('boot.img').read()==boot
 report={'target':'SM-G570F/on5xelte','purpose':'linux-usb-ssh-ecm-v1','stage':a.stage,'loader_commit':commit,'kernel_commit':manifest['kernel_input']['kernel_commit'],'BOOT_bytes':len(boot),'BOOT_sha256':sha(boot),'write_scope':['BOOT'],'network_or_SSH':True,'block_storage_support':manifest['kernel_input']['block_storage_support'],'eMMC_node_enabled':manifest['kernel_input']['eMMC_node_enabled'],'physical_storage_qualification':'pending' if a.stage=='storage' else 'not enabled','private_keys_embedded':False,'authorized_public_key_sha256':sha(authorized),'CI_gates':manifest['qemu_usb_ssh'],'local_delta':'Only root/.ssh directory and one authorized public key; every neutral CPIO record byte-identical; gzip container encoding can differ across Python/zlib versions','neutral_CPIO_sha256':sha(gzip.decompress(qualified_neutral)),'package_helper_sha256':sha(Path(__file__).read_bytes()),'rootfs_overlay':proof,'identity':identity,'physical_USB_SSH':'pending','physical_input_events':'pending' if a.stage!='usb' else 'not enabled in this stage','voltage_or_DVFS_changes':False}
 (out/'verification.json').write_text(json.dumps(report,indent=2)+'\n');(out/'SHA256SUMS').write_text(''.join(f'{sha(f.read_bytes())}  {f.relative_to(out)}\n'for f in sorted(out.rglob('*'))if f.is_file() and f.name!='SHA256SUMS'));print(json.dumps({k:report[k]for k in ['stage','BOOT_bytes','BOOT_sha256','local_delta']}))
if __name__=='__main__':main()
