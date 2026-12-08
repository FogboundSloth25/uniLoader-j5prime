#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Local private-device PFM provisioning. Never flashes. Never publishes device key."""
from pathlib import Path
import argparse,gzip,hashlib,importlib.util,json,os,stat,struct,subprocess,tarfile,tempfile
ROOT=Path(__file__).resolve().parents[1]
def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
Q=load('pfm_package_service',ROOT/'scripts/ci/on5xelte-service-qemu.py')
B=load('pfm_package_header',ROOT/'scripts/package-on5xelte-diagnostic.py')
sha=lambda b:hashlib.sha256(b).hexdigest()
def add_formatter(a,files,add):
 lock=ROOT/'experiments/on5xelte-service/mkfs-runtime-lock.json';proof=json.loads((a.mkfs_runtime/'result.json').read_text())
 assert proof['result']=='PASS' and proof['lock_sha256']==sha(lock.read_bytes())
 archive=a.mkfs_runtime/'root.tar.gz';assert sha(archive.read_bytes())==proof['archive_sha256']
 with tempfile.TemporaryDirectory(prefix='pfm-mkfs-')as directory:
  with tarfile.open(archive)as tar:tar.extractall(directory,filter='data')
  root=Path(directory)/'root'
  for name,digest in proof['files'].items():
   if name.startswith(('lib/','usr/lib/')) or name in ['sbin/mke2fs','sbin/e2fsck','etc/mke2fs.conf']:
    f=root/name;assert f.resolve().is_relative_to(root.resolve()) and sha(f.read_bytes())==digest
    dest='opt/validloader-pfm/'+name
    if f.is_symlink():value=os.readlink(f).encode();mode=stat.S_IFLNK|0o777
    else:value=f.read_bytes();mode=stat.S_IFREG|stat.S_IMODE(f.stat().st_mode)
    if dest in files:assert files[dest]==(value,mode),'Conflicting pinned runtime file: '+name
    else:add(dest,value,mode)
 add('etc/validloader-pfm/mkfs-runtime-lock.json',lock.read_bytes())
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--base-dir',type=Path,required=True);p.add_argument('--runtime',type=Path,required=True);p.add_argument('--keys',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--service-binary',type=Path,required=True);p.add_argument('--partition-map',type=Path,required=True);p.add_argument('--flash',action='store_true');p.add_argument('--kernel-input-dir',type=Path);p.add_argument('--kexec-binary',type=Path);p.add_argument('--mkfs-runtime',type=Path);p.add_argument('--userdata-write-policy',type=Path);a=p.parse_args();os.umask(0o077)
 a.runtime=a.runtime.resolve();a.keys=a.keys.resolve();a.service_binary=a.service_binary.resolve();a.partition_map=a.partition_map.resolve();base=a.base_dir.resolve();out=a.out.resolve();os.chdir(ROOT);out.mkdir(mode=0o700,parents=True,exist_ok=False)
 proof=json.loads((base/'verification.json').read_text());boot=(base/'boot.img').read_bytes();assert sha(boot)==proof['BOOT_sha256']
 # Signing material is never added; only this device's server credential is provisioned.
 files={};raw,trailer,old=Q.R.records((base/'initramfs.cpio.gz').read_bytes())
 def add(name,data,mode=stat.S_IFREG|0o644):
  assert name and not name.startswith('/') and '..'not in Path(name).parts
  for parent in reversed(Path(name).parents):
   n=str(parent)
   if n!='.' and n not in old and n not in files:files[n]=(b'',stat.S_IFDIR|0o755)
  files[name]=(data,mode)
 for name in ['pfm_protocol.py','pfm_tls.py','pfm_usb.py','pfm_network.py','pfm_backend.py','pfm_server.py','wear_policy.py',*(['flash_package.py','flash_store.py','flash_runtime.py','flash_server.py'] if a.flash else [])]:
  add('usr/lib/validloader-pfm/'+name,(ROOT/'tools/validloader-host'/name).read_bytes())
 add('usr/sbin/validloader-pfm-mode',(ROOT/'experiments/on5xelte-pfm/validloader-pfm-mode').read_bytes(),stat.S_IFREG|0o755)
 add('usr/sbin/validloader-service',a.service_binary.read_bytes(),stat.S_IFREG|0o755)
 add('usr/sbin/validloader-usb-ssh',(ROOT/'experiments/on5xelte-usb-ssh/validloader-usb-ssh').read_bytes(),stat.S_IFREG|0o755)
 add('usr/sbin/validloader-supervise',(ROOT/'experiments/on5xelte-usb-ssh/validloader-supervise').read_bytes(),stat.S_IFREG|0o755)
 for directory in ['lib','usr/lib','usr/bin']:
  for f in sorted((a.runtime/directory).rglob('*')):
   n=str(f.relative_to(a.runtime))
   if f.is_dir() or n.endswith(('.a','.o','.pyc')) or '/__pycache__/'in n or '/pkgconfig/'in n:continue
   if '/python3.14/test/'in n or '/python3.14/tkinter/'in n or '/python3.14/idlelib/'in n or '/python3.14/turtledemo/'in n:continue
   if directory=='usr/bin'and f.name not in ['python3','python3.14','openssl']:continue
   mode=f.lstat().st_mode
   if f.is_symlink():add('opt/validloader-pfm/'+n,os.readlink(f).encode(),stat.S_IFLNK|0o777)
   elif f.is_file():add('opt/validloader-pfm/'+n,f.read_bytes(),stat.S_IFREG|stat.S_IMODE(mode))
 for name in ['device-tls.crt','device-tls.key','client.pub.pem','programmer-signing.pub.pem',*(['package-signing.pub.pem'] if a.flash else [])]:
  add('etc/validloader-pfm/'+name,(a.keys/name).read_bytes(),stat.S_IFREG|0o600)
 cfg={'transport':'usb-ecm','state':'/run/validloader/pfm','certificate':'/etc/validloader-pfm/device-tls.crt','device_key':'/etc/validloader-pfm/device-tls.key','client_public_key':'/etc/validloader-pfm/client.pub.pem','programmer_public_key':'/etc/validloader-pfm/programmer-signing.pub.pem','partition_labels':json.loads(a.partition_map.read_text()),'build':subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD'],text=True).strip()}
 add('etc/validloader-pfm/device.json',json.dumps(cfg,sort_keys=True).encode(),stat.S_IFREG|0o600)
 if a.flash:
  if not a.kexec_binary or not a.kernel_input_dir or not a.mkfs_runtime:raise ValueError('Flash needs qualified source kernel, static kexec-tools and formatter runtime')
  kproof=json.loads((a.kexec_binary.parent/'provenance.json').read_text())
  assert kproof['source']=='12469cc6e39de77bb31e1dadfbd10c5d0282d45b' and kproof['binary_sha256']==sha(a.kexec_binary.read_bytes())
  add_formatter(a,files,add)
  if a.userdata_write_policy:
   import sys
   sys.path.insert(0,str(ROOT/'tools/validloader-host'))
   import wear_policy
   envelope=json.loads(a.userdata_write_policy.read_text());policy=wear_policy.signed_payload(envelope,a.keys/'programmer-signing.pub.pem')
   assert policy['scope']=='userdata-filesystem' and policy['life_time']==['0x0b','0x0b']
   wear_policy.userdata_allowed({k:policy[k] for k in ['cid','life_time','pre_eol']},a.userdata_write_policy,a.keys/'programmer-signing.pub.pem')
   add('etc/validloader-pfm/userdata-write-policy.json',a.userdata_write_policy.read_bytes(),stat.S_IFREG|0o600)
  add('sbin/mkfs.ext4',b'#!/bin/sh\nexport MKE2FS_CONFIG=/opt/validloader-pfm/etc/mke2fs.conf\nexec /opt/validloader-pfm/lib/ld-musl-aarch64.so.1 --library-path /opt/validloader-pfm/usr/lib:/opt/validloader-pfm/lib /opt/validloader-pfm/sbin/mke2fs -t ext4 "$@"\n',stat.S_IFREG|0o755)
  add('service-init',(ROOT/'experiments/on5xelte-service/service-init').read_bytes(),stat.S_IFREG|0o755)
  add('usr/sbin/validloader-usb-control',(ROOT/'experiments/on5xelte-service/validloader-usb-control').read_bytes(),stat.S_IFREG|0o755)
  add('usr/sbin/kexec',a.kexec_binary.read_bytes(),stat.S_IFREG|0o755)
  files.pop('usr/sbin/validloader-usb-ssh',None)
 # OpenSSL verifies signatures in the same signed ARM64 runtime as Python.
 add('usr/bin/openssl',b'#!/bin/sh\nexec /opt/validloader-pfm/lib/ld-musl-aarch64.so.1 --library-path /opt/validloader-pfm/usr/lib:/opt/validloader-pfm/lib /opt/validloader-pfm/usr/bin/openssl "$@"\n',stat.S_IFREG|0o755)
 data=bytearray();inode=100000
 def record(name,value,mode):
  nonlocal inode
  inode+=1;fields=[inode,mode,0,0,2 if stat.S_ISDIR(mode)else 1,0,len(value),0,0,0,0,len(name.encode())+1,0]
  b=b'070701'+b''.join(f'{v:08x}'.encode()for v in fields)+name.encode()+b'\0';b+=bytes(-len(b)%4);b+=value;b+=bytes(-len(b)%4);return b
 for name,item in old.items():
  ssh_private = name.startswith(('root/.ssh/','etc/dropbear/')) or name in ['usr/sbin/dropbear','usr/bin/dropbearkey','usr/sbin/validloader-usb-ssh']
  if name not in files and not (a.flash and ssh_private):data+=item['raw']
 for name,(value,mode)in files.items():data+=record(name,value,mode)
 data+=record('TRAILER!!!',b'',0);ramdisk=gzip.compress(data,compresslevel=9,mtime=0)
 _,_,check=Q.R.records(ramdisk)
 for name,(value,mode)in files.items():assert check[name]['data']==value and check[name]['fields'][1]==mode
 (out/'initramfs.cpio.gz').write_bytes(ramdisk)
 # Preserve qualified Image/DTB; only bounded loader/initramfs layers are rebuilt.
 ci=base;imagebase=ROOT.parents[0]/'validloader-full-design/ci-47561639773/artifact'
 image=((a.kernel_input_dir/'kernel-input/Image') if a.kernel_input_dir else imagebase/'kernel-input/Image').read_bytes();dtb=((a.kernel_input_dir/'phone-service/on5xelte-service.dtb') if a.kernel_input_dir else base/'on5xelte-service.dtb').read_bytes()
 if not a.kernel_input_dir:assert sha(image)==proof['Image_sha256']
 if a.flash:
  config=(a.kernel_input_dir/'kernel-input/resolved.config').read_text()
  assert all(x in config for x in ['CONFIG_KEXEC=y','CONFIG_SUSPEND=y','CONFIG_EXT4_FS=y','CONFIG_FILE_LOCKING=y'])
 (out/'on5xelte-service.dtb').write_bytes(dtb)
 with tempfile.TemporaryDirectory(prefix='pfm-loader-',dir=ROOT/'artifacts')as tmp:
  b=Path(tmp);(b/'loader.config').write_bytes((imagebase/'phone-service/loader.config').read_bytes());identity=Q.S.loader(out,image,dtb,ramdisk,b,phone=True)
 header,parts=B.unpack(boot);parts=[(out/'uniLoader.bin').read_bytes(),*parts[1:]];header=bytearray(header);struct.pack_into('<I',header,8,len(parts[0]));header[576:608]=B.digest(parts)+bytes(12)
 result=bytes(header)
 for part in parts:result+=part+bytes(-len(part)%2048)
 result+=b'SEANDROIDENFORCE';assert len(result)<33554432-4096
 (out/'boot.img').write_bytes(result)
 report={'source_commit':cfg['build'],'BOOT_bytes':len(result),'BOOT_sha256':sha(result),'base_BOOT_sha256':proof['BOOT_sha256'],'Image_unchanged':sha(image)==proof['Image_sha256'],'Image_sha256':sha(image),'flash_profile':a.flash,'private_device_identity_key_provisioned':True,'private_client_or_signing_keys_embedded':False,'phone_actions':[],'hardware_acceptance':'pending','runtime_lock_sha256':sha((ROOT/'experiments/on5xelte-pfm/runtime-lock.json').read_bytes()),'service_binary_sha256':sha(a.service_binary.read_bytes()),'source_files':{str(f.relative_to(ROOT)):sha(f.read_bytes()) for f in [*(ROOT/'tools/validloader-host').glob('*.py'),ROOT/'experiments/on5xelte-pfm/validloader-pfm-mode',ROOT/'experiments/on5xelte-service/validloader-service.c']},'identity':identity}
 (out/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({k:v for k,v in report.items()if k!='identity'},indent=2))
if __name__=='__main__':main()
