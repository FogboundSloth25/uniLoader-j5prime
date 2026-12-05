#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Append verified RAM-test payloads; preserve every original newc record verbatim.
This is an explicit runtime overlay, not an apk database installation/upgrade.
Private keys are generated at runtime, never accepted as packaging inputs.
"""
from pathlib import Path, PurePosixPath
import argparse, base64, gzip, hashlib, io, json, stat, struct, tarfile, urllib.request
ROOT=Path(__file__).resolve().parents[2]
EXPERIMENT=ROOT/'experiments/on5xelte-usb-ssh'
sha=lambda b:hashlib.sha256(b).hexdigest()

def records(blob):
    raw=gzip.decompress(blob);at=0;items={}
    while True:
        start=at
        assert raw[at:at+6]==b'070701','Expected newc'
        f=[int(raw[at+6+i*8:at+14+i*8],16) for i in range(13)]
        end=at+110+f[11];name=raw[at+110:end-1].decode();at=(end+3)&~3
        data=raw[at:at+f[6]];assert len(data)==f[6];at=(at+f[6]+3)&~3
        if name=='TRAILER!!!':return raw,start,items
        name=name.removeprefix('./').rstrip('/')
        assert name not in items,name
        items[name]={'fields':f,'data':data,'raw':raw[start:at]}

def public_key(blob):
    fields=blob.decode('ascii').strip().split()
    assert len(fields) in (2,3) and fields[0]=='ssh-ed25519','Exactly one Ed25519 public key required'
    raw=base64.b64decode(fields[1],validate=True)
    assert raw==struct.pack('>I',11)+b'ssh-ed25519'+struct.pack('>I',32)+raw[-32:] and len(raw)==51
    return (fields[0]+' '+fields[1]+'\n').encode()

def build(base,cache,authorized=None,lab_dir=None):
    lock=json.loads((EXPERIMENT/'apk-lock.json').read_text());assert sha(base)==lock['base_initramfs_sha256']
    raw,trailer,old=records(base);extra={}
    def add(name,data,mode):
        path=PurePosixPath(name);assert not path.is_absolute() and '..' not in path.parts and name
        for parent in reversed(path.parents):
            if str(parent)!='.' and str(parent) not in old and str(parent) not in extra:add(str(parent),b'',stat.S_IFDIR|0o755)
        if name in old:
            assert stat.S_ISDIR(mode) and stat.S_ISDIR(old[name]['fields'][1]),'Existing file collision: '+name
            return
        if name in extra:
            assert extra[name]==(data,mode),'Conflicting new payload: '+name
        else:extra[name]=(data,mode)
    packages=[]
    for row in lock['packages']:
        data=(cache/row['file']).read_bytes()
        assert len(data)==row['bytes'] and sha(data)==row['sha256'],row['file']
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            for item in tar.getmembers():
                name=item.name.removeprefix('./').rstrip('/')
                if not name or name.startswith('.'):continue
                if item.isdir():add(name,b'',stat.S_IFDIR|(item.mode&0o777))
                elif item.isreg():add(name,tar.extractfile(item).read(),stat.S_IFREG|(item.mode&0o777))
                elif item.issym():
                    target=PurePosixPath(item.linkname)
                    assert not target.is_absolute() and '..' not in target.parts
                    add(name,item.linkname.encode(),stat.S_IFLNK|0o777)
                else:raise ValueError('Unsupported APK payload type '+name)
        packages.append(row)
    for name,source in [('usb-ssh-init','usb-ssh-init'),('usr/sbin/validloader-usb-ssh','validloader-usb-ssh'),('usr/sbin/validloader-find-udc','validloader-find-udc'),('usr/sbin/validloader-supervise','validloader-supervise')]:add(name,(EXPERIMENT/source).read_bytes(),stat.S_IFREG|0o755)
    add('etc/validloader-hostname',b'validloader-j5prime\n',stat.S_IFREG|0o644)
    add('etc/validloader-soc',b'Samsung Exynos 7570\n',stat.S_IFREG|0o644)
    lab_dir=Path(lab_dir) if lab_dir is not None else ROOT/'artifacts/on5xelte-lab'
    binary=(lab_dir/'validloader-lab').read_bytes();provenance=json.loads((lab_dir/'provenance.json').read_text())
    assert binary[:4]==b'\x7fELF' and struct.unpack_from('<H',binary,18)[0]==183
    assert sha(binary)==provenance['binary_sha256']
    assert sha((ROOT/'experiments/on5xelte-lab/validloader-lab.c').read_bytes())==provenance['source_sha256']
    assert sha((ROOT/'include/lib/video/font.h').read_bytes())==provenance['font_sha256']
    add('usr/sbin/validloader-lab',binary,stat.S_IFREG|0o755)
    reboot=(lab_dir/'validloader-reboot').read_bytes()
    assert sha(reboot)==provenance['reboot_binary_sha256']
    assert sha((EXPERIMENT/'validloader-reboot.c').read_bytes())==provenance['reboot_source_sha256']
    assert reboot[:4]==b'\x7fELF' and struct.unpack_from('<H',reboot,18)[0]==183
    add('usr/sbin/validloader-reboot',reboot,stat.S_IFREG|0o755)
    if authorized is not None:
        add('root/.ssh',b'',stat.S_IFDIR|0o700)
        add('root/.ssh/authorized_keys',public_key(authorized),stat.S_IFREG|0o600)
    output=bytearray(raw[:trailer]);inode=max([x['fields'][0] for x in old.values()]+[0])+1
    for name,(data,mode) in extra.items():
        f=[inode,mode,0,0,2 if stat.S_ISDIR(mode) else 1,0,len(data),0,0,0,0,len(name.encode())+1,0];inode+=1
        item=b'070701'+b''.join(f'{x:08x}'.encode()for x in f)+name.encode()+b'\0';item+=bytes(-len(item)%4);item+=data;item+=bytes(-len(item)%4);output+=item
    output+=raw[trailer:];result=gzip.compress(output,compresslevel=9,mtime=0)
    _,_,new=records(result)
    assert all(new[k]['raw']==v['raw'] for k,v in old.items())
    assert set(new)-set(old)==set(extra)
    assert not any('host_ed25519' in n or 'id_ed25519' in n for n in new)
    assert not any(v['data'].startswith((b'-----BEGIN OPENSSH PRIVATE KEY-----',b'-----BEGIN RSA PRIVATE KEY-----',b'-----BEGIN PRIVATE KEY-----')) for v in new.values())
    report={'base_sha256':sha(base),'result_sha256':sha(result),'original_records_preserved':len(old),'added_records':{k:{'mode':oct(v[1]),'bytes':len(v[0]),'sha256':sha(v[0])}for k,v in extra.items()},'packages':packages,'authorization_present':authorized is not None,'private_keys_embedded':False,'package_database':'Original retained; explicit RAM-test runtime overlay'}
    return result,report

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--base',type=Path,required=True);p.add_argument('--cache',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--authorized-key',type=Path);p.add_argument('--download',action='store_true');p.add_argument('--lab-dir',type=Path);a=p.parse_args();a.cache.mkdir(parents=True,exist_ok=True)
    for row in json.loads((EXPERIMENT/'apk-lock.json').read_text())['packages']:
        f=a.cache/row['file']
        if not f.exists() and a.download:
            data=urllib.request.urlopen(row['url'],timeout=60).read();assert len(data)==row['bytes'] and sha(data)==row['sha256'];f.write_bytes(data)
    blob,report=build(a.base.read_bytes(),a.cache,a.authorized_key.read_bytes() if a.authorized_key else None,lab_dir=a.lab_dir);a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_bytes(blob);a.out.with_suffix('.json').write_text(json.dumps(report,indent=2)+'\n')
if __name__=='__main__':main()
