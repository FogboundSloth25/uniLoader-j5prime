#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Real TLS and native programmer I/O on disposable regular-file fixtures only."""
from pathlib import Path
import argparse,hashlib,importlib.util,json,os,socket,struct,subprocess,tempfile,threading
import pfm_protocol as P
import pfm_server as S
from pfm_backend import Backend,mmc_identity
from pfm_network import SocketStream
spec=importlib.util.spec_from_file_location('pfm_cli',Path(__file__).with_name('validloader-pfm.py'));C=importlib.util.module_from_spec(spec);spec.loader.exec_module(C)
class Stream(SocketStream):
 def read(self,size,timeout):self.s.settimeout(timeout);return self.s.recv(min(size,997))
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--arm64',action='store_true');a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True)
 repo=Path(__file__).resolve().parents[2];checks=[]
 # A synchronous endpoint-like syscall must actually be interrupted, not only
 # preceded by select(). This pipe deliberately has no writer supplying data.
 import signal,time
 from pfm_usb import FunctionFS
 owner=FunctionFS.__new__(FunctionFS);owner.io_pending=False
 prior=signal.signal(signal.SIGALRM,owner.interrupt_io);readfd,writefd=os.pipe()
 try:
  start=time.monotonic()
  try:owner.perform_io(os.read,readfd,1,start+.03);raise AssertionError('blocking IO deadline not enforced')
  except TimeoutError:pass
  assert time.monotonic()-start<1 and not owner.io_pending
  checks.append('synchronous USB-like syscall deadline cancels real blocked IO')
 finally:
  signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,prior);os.close(readfd);os.close(writefd)
 # Home/TERM must wake a real idle network read, without waiting for its
 # normal 30-second peer deadline or sending any signal to a programmer.
 one,two=socket.socketpair();raw=SocketStream(one);S.active_network_raw=raw
 prior=signal.signal(signal.SIGALRM,S.stop)
 try:
  start=time.monotonic();signal.setitimer(signal.ITIMER_REAL,.03)
  try:raw.read(1,5);raise AssertionError('mode termination left socket open')
  except OSError:pass
  assert S.stopping and time.monotonic()-start<1
  checks.append('mode termination cancels real idle network recv without programmer signal')
 finally:
  signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,prior)
  S.active_network_raw=None;S.stopping=False;one.close();two.close()
 with tempfile.TemporaryDirectory(prefix='pfm-integration-')as tmp:
  # Reproduce physical BOOT=259:2, not only regular-file fixture IO.
  t=Path(tmp);sysroot=t/'sys-block';card=t/'devices/block/mmcblk0';card.mkdir(parents=True)
  (card/'device').mkdir();(card/'device/type').write_text('MMC\n');(card/'dev').write_text('179:0\n')
  part=card/'mmcblk0p10';part.mkdir();(part/'dev').write_text('259:2\n')
  sysroot.mkdir();(sysroot/'mmcblk0').symlink_to(card);(sysroot/'mmcblk0p10').symlink_to(part)
  import types,stat
  node=types.SimpleNamespace(st_mode=stat.S_IFBLK|0o600,st_rdev=os.makedev(259,2))
  assert mmc_identity('mmcblk0p10',node,sysroot)==(259,2);checks.append('extended MMC major259 BOOT accepted by exact sysfs lineage')
  node.st_rdev=os.makedev(259,3)
  try:mmc_identity('mmcblk0p10',node,sysroot);raise AssertionError('forged device number accepted')
  except P.ProtocolError:checks.append('forged MMC dev number refused')
  (sysroot/'mmcblk0p10').unlink();other=t/'other/mmcblk0p10';other.mkdir(parents=True);(sysroot/'mmcblk0p10').symlink_to(other)
  try:mmc_identity('mmcblk0p10',node,sysroot);raise AssertionError('unrelated parent accepted')
  except P.ProtocolError:checks.append('unrelated MMC parent refused')
  keys=t/'keys';subprocess.run(['python3',str(Path(__file__).with_name('validloader-pfm-keys.py')),'--out',str(keys)],check=True,stdout=subprocess.DEVNULL)
  prefix=['qemu-aarch64','-cpu','cortex-a53'] if a.arm64 else []
  if a.arm64:assert os.environ.get('GITHUB_ACTIONS')=='true','All QEMU runs belong to Actions'
  native=t/'native';subprocess.run(['aarch64-linux-gnu-gcc' if a.arm64 else 'cc',*(['-static','-march=armv8-a','-mbranch-protection=none'] if a.arm64 else []),'-O2','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-DPFM_FILE_FIXTURE',str(repo/'experiments/on5xelte-pfm/programmer.c'),'-o',str(native)],check=True)
  # Signed synthetic AArch64 ELF exercises the container/auth boundary. The
  # already-verified payload is explicitly substituted with native x86 code
  # only in this harness so real IO can run without local QEMU.
  elf=bytearray(64);elf[:7]=b'\x7fELF\x02\x01\x01';struct.pack_into('<HHI',elf,16,2,183,1)
  payload=native.read_bytes() if a.arm64 else bytes(elf)
  programmer=P.pack_programmer(payload,keys/'programmer-signing.pem')
  device=t/'device';original=os.urandom(2*1024*1024);device.write_bytes(original)
  certificate=__import__('ssl').PEM_cert_to_DER_cert((keys/'device-tls.crt').read_text());identity=hashlib.sha256(certificate).hexdigest()
  cfg={'state':str(t/'state'),'fixture':str(device),'programmer_prefix':prefix,'certificate':str(keys/'device-tls.crt'),'device_key':str(keys/'device-tls.key'),'client_public_key':str(keys/'client.pub.pem'),'programmer_public_key':str(keys/'programmer-signing.pub.pem')}
  host={'ca':str(keys/'tls-ca.crt'),'device_fingerprint':identity,'client_key':str(keys/'client.pem')}
  opened=[]
  def factory(payload,manifest,config):
   assert payload==(native.read_bytes() if a.arm64 else bytes(elf));opened.append(True);return Backend(native.read_bytes(),manifest,config)
  old=S.Backend;S.Backend=factory
  def connect(h=host,program=programmer):
   one,two=socket.socketpair();thread=threading.Thread(target=S.serve,args=(Stream(one),cfg),daemon=True);thread.start()
   try:return C.Client(Stream(two),h,program),thread
   except BaseException:two.close();thread.join(4);raise
  try:
   cli,thread=connect()
   try:
    assert cli.call('partitions')['partitions'][0]['bytes']==len(original);checks.append('authenticated partitions')
    target=t/'dump';result=cli.read({'target':'fixture'},target);assert target.read_bytes()==original;checks.append('fragmented TLS full dump + end-to-end digest')
    data=os.urandom(1024*1024+512);src=t/'new';src.write_bytes(data);receipt=t/'receipt'
    result=cli.write({'target':'fixture','offset':512},src,receipt);assert result['state']=='verified';assert device.read_bytes()==original[:512]+data+original[512+len(data):];checks.append('native write/fsync/independent readback + untouched boundaries')
    assert cli.call('status')['id']==result['id'];checks.append('persistent RAM receipt')
   finally:cli.close();thread.join(4);assert not thread.is_alive()
   cli,thread=connect()
   try:
    assert cli.call('status')['state']=='verified';checks.append('status survives new authenticated session')
    try:cli.call('hash',target='../../etc/passwd',offset=0,length=512);raise AssertionError('unsafe target accepted')
    except P.ProtocolError:checks.append('path injection refused')
   finally:cli.close();thread.join(4)
   # Multi-transaction whole-image path and explicit final-sector padding.
   cfg['max_write_bytes']=1024*1024
   cli,thread=connect()
   try:
    src=t/'batch';batch=os.urandom(1024*1024+13);src.write_bytes(batch)
    value=cli.write_image({'target':'fixture','offset':0},src,t/'batch-receipt',True)
    padded=batch+bytes(-len(batch)%512)
    assert value['state']=='verified' and device.read_bytes()[:len(padded)]==padded
    assert len(value['transactions'])==2;checks.append('bounded RAM batch with explicit final-sector padding')
   finally:cli.close();thread.join(4)
   # Disconnect before commit must leave physical storage untouched.
   before=device.read_bytes();cli,thread=connect()
   cli.f.send_json({'op':'write','arguments':{'target':'fixture','offset':0,'length':1024,'sha256':P.sha(b'x'*1024),'id':'b'*32}});cli.reply()
   cli.f.send(2,b'x'*512);cli.reply();cli.close();thread.join(4)
   assert device.read_bytes()==before;checks.append('disconnect before commit performs zero storage writes')
   count=len(opened)
   wrong=dict(host);wrong['client_key']=str(keys/'programmer-signing.pem')
   try:connect(wrong);raise AssertionError('wrong key accepted')
   except (P.ProtocolError,OSError):pass
   assert len(opened)==count;checks.append('wrong client cannot instantiate storage backend')
   changed=bytearray(programmer);changed[-1]^=1
   try:connect(program=bytes(changed));raise AssertionError('bad programmer accepted')
   except (P.ProtocolError,OSError):pass
   assert len(opened)==count;checks.append('bad programmer cannot instantiate storage backend')
   b=Backend(native.read_bytes(),{},cfg)
   try:
    before=device.read_bytes();b.begin({'target':'fixture','offset':0,'length':512,'sha256':'0'*64,'id':'a'*32});b.chunk(b'x'*512)
    try:b.commit();raise AssertionError('bad digest committed')
    except P.ProtocolError:pass
    assert device.read_bytes()==before;checks.append('corrupt staged image causes zero storage writes')
   finally:b.close()
   for off,length in [(-512,512),(0,0),(1,512),(0,513),(len(original),512),(2**64,512)]:
    b=Backend(native.read_bytes(),{},cfg)
    try:
     try:b.region({'target':'fixture','offset':off,'length':length});raise AssertionError('bad region accepted')
     except P.ProtocolError:pass
    finally:b.close()
   checks.append('range/overflow/alignment negatives')
   selected=C.programmer_path(None,prompt=lambda question:str(src),interactive=True);assert selected==src;checks.append('missing programmer prompts interactively')
   try:C.programmer_path(None,interactive=False);raise AssertionError('noninteractive prompt')
   except P.ProtocolError:checks.append('noninteractive missing programmer refuses with option hint')
   for op,off,length in [('read','1','512'),('write','0',str(len(original)+512))]:
    r=subprocess.run([*prefix,str(native),op,str(device),off,length],input=b'',capture_output=True);assert r.returncode!=0
   checks.append('native programmer independently enforces geometry')
  finally:S.Backend=old
 result={'result':'PASS','checks':checks,'count':len(checks),'ARM64':a.arm64,'boundary':('Actual AArch64 signed executable under Cortex-A53 QEMU user in Actions; regular-file media, no USB/MMC hardware' if a.arm64 else 'Native fixture I/O and real TLS1.3 over fragmented socketpair; synthetic ARM64 signed container, x86 executable substitution only in harness; no USB/MMC hardware or local QEMU')}
 (a.out/'result.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))
if __name__=='__main__':main()
