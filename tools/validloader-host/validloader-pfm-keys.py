#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Create separate PFM/package/programmer keys. Never overwrite an existing store."""
from pathlib import Path
import argparse,hashlib,json,os,secrets,shutil,stat,subprocess,tempfile

def run(args,**kw):return subprocess.run(['openssl',*args],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,**kw)
def verify(store):
 manifest=json.loads((store/'public-manifest.json').read_text())
 if stat.S_IMODE(store.stat().st_mode)!=0o700:raise ValueError('Key directory must have mode 0700')
 for name in ['client','programmer-signing','package-signing']:
  private=store/(name+'.pem');public=store/(name+'.pub.pem')
  if stat.S_IMODE(private.stat().st_mode)!=0o600:raise ValueError('Private key must have mode 0600: '+private.name)
  derived=run(['pkey','-in',str(private),'-pubout']).stdout
  if derived!=public.read_bytes():raise ValueError('Private/public mismatch: '+name)
 for filename in ['tls-ca.key','device-tls.key']:
  if stat.S_IMODE((store/filename).stat().st_mode)!=0o600:raise ValueError('Private key permission mismatch')
 for name,digest in manifest['public_files'].items():
  if hashlib.sha256((store/name).read_bytes()).hexdigest()!=digest:raise ValueError('Public trust file changed: '+name)
 run(['verify','-CAfile',str(store/'tls-ca.crt'),'-purpose','sslserver',str(store/'device-tls.crt')])
 return manifest

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);a=p.parse_args();store=a.out.resolve();os.umask(0o077)
 if store.exists():
  verify(store);print(json.dumps({'result':'VERIFIED_EXISTING','directory':str(store),'keys_regenerated':False}));return
 store.parent.mkdir(parents=True,exist_ok=True)
 temporary=Path(tempfile.mkdtemp(prefix='.pfm-keys-',dir=store.parent));temporary.chmod(0o700)
 try:
  for name in ['client','programmer-signing','package-signing']:
   private=temporary/(name+'.pem');public=temporary/(name+'.pub.pem')
   run(['genpkey','-algorithm','ED25519','-out',str(private)]);private.chmod(0o600)
   public.write_bytes(run(['pkey','-in',str(private),'-pubout']).stdout);public.chmod(0o644)
  for name in ['tls-ca','device-tls']:
   private=temporary/(name+'.key');run(['genpkey','-algorithm','ED25519','-out',str(private)]);private.chmod(0o600)
  run(['req','-new','-x509','-config','/dev/null','-key',str(temporary/'tls-ca.key'),'-out',str(temporary/'tls-ca.crt'),'-days','3650','-subj','/CN=validloader PFM private CA','-addext','basicConstraints=critical,CA:TRUE,pathlen:0','-addext','keyUsage=critical,keyCertSign,cRLSign','-addext','subjectKeyIdentifier=hash'])
  run(['req','-new','-config','/dev/null','-key',str(temporary/'device-tls.key'),'-out',str(temporary/'device-tls.csr'),'-subj','/CN=validloader-pfm'])
  extensions=temporary/'device-extensions.cnf';extensions.write_text('basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:validloader-pfm\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n')
  run(['x509','-req','-in',str(temporary/'device-tls.csr'),'-CA',str(temporary/'tls-ca.crt'),'-CAkey',str(temporary/'tls-ca.key'),'-set_serial',str(secrets.randbits(127)+1),'-days','3650','-extfile',str(extensions),'-out',str(temporary/'device-tls.crt')])
  public=['client.pub.pem','programmer-signing.pub.pem','package-signing.pub.pem','tls-ca.crt','device-tls.crt']
  for name in public:(temporary/name).chmod(0o644)
  manifest={'version':1,'roles_separate':True,'algorithms':{'client':'Ed25519 challenge signature','programmer':'Ed25519 signed container','package':'Ed25519 manifest signature','channel':'TLS1.3; dedicated CA and device identity'},'public_files':{n:hashlib.sha256((temporary/n).read_bytes()).hexdigest()for n in public},'hardware_attestation':False,'private_keys_in_public_CI':False}
  (temporary/'public-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
  verify(temporary)
  # Refuse replacement even if another owner created the directory meanwhile.
  if store.exists():raise ValueError('Destination appeared during generation; refusing overwrite')
  temporary.rename(store)
 except BaseException:
  # Preserve a protected partial store for inspection; never silently regenerate.
  print('Key generation did not complete; protected partial directory retained: '+str(temporary),file=__import__('sys').stderr);raise
 print(json.dumps({'result':'CREATED_AND_VERIFIED','directory':str(store),'separate_roles':5,'keys_regenerated':False,'private_key_material_printed':False}))
if __name__=='__main__':main()
