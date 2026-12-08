#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Package public Linux host tools. Never includes client or signing secrets."""
from pathlib import Path
import argparse
import hashlib
import json
import tarfile

ROOT = Path(__file__).resolve().parents[1]
FILES = ['validloader.py','flash_package.py','flash_store.py','flash_runtime.py','flash_server.py',
         'pfm_protocol.py','pfm_tls.py','pfm_usb.py','pfm_network.py','pfm_backend.py','wear_policy.py',
         'validloader-pfm.py','validloader-pfm-pack.py','validloader-media-policy.py','FLASH-README.md']

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--package-public-key',type=Path,required=True);a=p.parse_args()
    if a.out.exists():raise SystemExit('Output exists')
    import sys
    sys.path.insert(0,str(ROOT/'tools/validloader-host'))
    # Parse public material, and explicitly reject a private-key input.
    data=a.package_public_key.read_bytes()
    if b'PRIVATE KEY' in data or b'BEGIN PUBLIC KEY' not in data:raise SystemExit('A public package key is required')
    import subprocess
    subprocess.run(['openssl','pkey','-pubin','-in',a.package_public_key,'-noout'],check=True,capture_output=True)
    with tarfile.open(a.out,'w:gz')as tar:
        checksums={}
        for name in FILES:
            path=ROOT/'tools/validloader-host'/name
            tar.add(path,arcname='validloader-host/'+name)
            checksums[name]=hashlib.sha256(path.read_bytes()).hexdigest()
        tar.add(a.package_public_key,arcname='validloader-host/package-signing.pub.pem')
        checksums['package-signing.pub.pem']=hashlib.sha256(data).hexdigest()
        import io
        proof=json.dumps({'files':checksums,'secrets_included':False,'programmer_bin_included':False},indent=2).encode()+b'\n'
        info=tarfile.TarInfo('validloader-host/contents.json');info.size=len(proof);info.mode=0o644;tar.addfile(info,io.BytesIO(proof))
    print(json.dumps({'archive':str(a.out),'sha256':hashlib.sha256(a.out.read_bytes()).hexdigest(),'private_credentials':False}))

if __name__=='__main__':main()
