#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actions-only smoke test of the exact pinned musl/Python/OpenSSL runtime."""
from pathlib import Path
import hashlib,json,os,subprocess,tarfile,urllib.request
assert os.environ.get('GITHUB_ACTIONS')=='true','All QEMU belongs to Actions'
root=Path(__file__).resolve().parents[2];out=root/'dist/pfm/runtime';out.mkdir(parents=True)
lock=json.loads((root/'experiments/on5xelte-pfm/runtime-lock.json').read_text());stage=out/'root';stage.mkdir()
for row in lock['packages']:
 data=urllib.request.urlopen(row['url'],timeout=60).read();assert len(data)==row['bytes'] and hashlib.sha256(data).hexdigest()==row['sha256']
 path=out/row['file'];path.write_bytes(data)
 with tarfile.open(path)as tar:
  for item in tar.getmembers():
   if item.name.startswith('.'):continue
   target=stage/item.name
   assert target.resolve().is_relative_to(stage.resolve())
   if item.isdir():target.mkdir(parents=True,exist_ok=True)
   elif item.isreg():target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(tar.extractfile(item).read());target.chmod(item.mode)
   elif item.issym():
    assert not item.linkname.startswith('/') and (target.parent/item.linkname).resolve().is_relative_to(stage.resolve())
    target.parent.mkdir(parents=True,exist_ok=True);target.unlink(missing_ok=True);target.symlink_to(item.linkname)
loader=stage/'lib/ld-musl-aarch64.so.1';libraries=str(stage/'usr/lib')+':'+str(stage/'lib')
env={**os.environ,'PYTHONHOME':str(stage/'usr'),'PYTHONPATH':str(root/'tools/validloader-host'),'PYTHONDONTWRITEBYTECODE':'1'}
cmd=['qemu-aarch64','-cpu','cortex-a53',str(loader),'--library-path',libraries,str(stage/'usr/bin/python3'),'-c','import ssl,hashlib,json,pfm_protocol,pfm_tls,pfm_usb,pfm_network,pfm_backend,pfm_server;print(ssl.OPENSSL_VERSION);print("PFM_ARM64_RUNTIME_IMPORTS_PASS")']
r=subprocess.run(cmd,env=env,check=True,capture_output=True,text=True);(out/'python.txt').write_text(r.stdout+r.stderr)
r=subprocess.run(['qemu-aarch64','-cpu','cortex-a53',str(loader),'--library-path',libraries,str(stage/'usr/bin/openssl'),'version'],check=True,capture_output=True,text=True);(out/'openssl.txt').write_text(r.stdout+r.stderr)
(out/'result.json').write_text(json.dumps({'result':'PASS','runtime':'Pinned Alpine musl/Python/OpenSSL on Cortex-A53 QEMU user','packages':lock['packages'],'hardware':'not tested'},indent=2)+'\n')
