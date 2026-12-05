#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""PFM negative gates and bounded parsing with ephemeral keys, never a real disk."""
from pathlib import Path
import copy,importlib.util,json,os,struct,subprocess,sys,tempfile
sys.path.insert(0,str(Path(__file__).resolve().parent))
import pfm_protocol as P
class Backend:
 def __init__(self,payload,manifest):self.calls=[];self.closed=False
 def command(self,op,args):
  self.calls.append(op)
  if op=='read':
   offset,length=P.checked_region(args['offset'],args['length'],16);return bytes(range(16))[offset:offset+length]
  return {'ok':True}
 def close(self):self.closed=True
class Channel:
 def __init__(self,data=b''):self.data=data;self.requests=[];self.output=bytearray()
 def read_exact(self,n):
  self.requests.append(n)
  if len(self.data)<n:raise P.ProtocolError('Short test channel')
  result,self.data=self.data[:n],self.data[n:];return result
 def write_all(self,data):self.output.extend(data)

def main():
 tests=0;opens=[]
 def denied(fn):
  nonlocal tests
  try:fn()
  except P.ProtocolError:tests+=1;return
  raise AssertionError('A required refusal succeeded')
 def factory(payload,manifest):opens.append(True);return Backend(payload,manifest)
 with tempfile.TemporaryDirectory(prefix='pfm-contract-')as tmp:
  d=Path(tmp);keys=d/'keys';generator=Path(__file__).with_name('validloader-pfm-keys.py')
  subprocess.run([sys.executable,str(generator),'--out',str(keys)],check=True,capture_output=True)
  wrong=d/'wrong.pem';subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',str(wrong)],check=True,capture_output=True)
  elf=bytearray(128);elf[:7]=b'\x7fELF\x02\x01\x01';struct.pack_into('<HHI',elf,16,2,183,1)
  container=P.pack_programmer(bytes(elf),keys/'programmer-signing.pem');manifest,payload=P.unpack_programmer(container,keys/'programmer-signing.pub.pem');assert payload==bytes(elf);tests+=1
  def session():return P.Session(keys/'client.pub.pem',keys/'programmer-signing.pub.pem','a'*64,'test-only',factory)
  s=session()
  for op in ['info','partitions','read','write','hash','flush','status','reboot']:denied(lambda op=op:s.perform(op,{}))
  denied(lambda:s.load_programmer(container));assert not opens
  for mutation in ['wrong-key','nonce','replay','version-type','bad-signature']:
   s=session();reply=P.auth_reply(s.hello(),container,wrong if mutation=='wrong-key'else keys/'client.pem')
   if mutation=='nonce':reply['challenge']['device_nonce']='b'*64
   if mutation=='replay':s=session()
   if mutation=='version-type':reply['challenge']['version']=True
   if mutation=='bad-signature':reply['signature']='!'+reply['signature'][1:]
   denied(lambda:s.authenticate(reply));assert s.state=='CLOSED'and not opens
   denied(lambda:s.perform('read',{'offset':0,'length':1}))
  s=session();reply=P.auth_reply(s.hello(),container,keys/'client.pem');s.authenticate(reply);assert s.state=='AUTHENTICATED'and not opens
  denied(lambda:s.perform('read',{'offset':0,'length':1}));assert not opens
  damaged=container[:-1]+bytes([container[-1]^1]);denied(lambda:s.load_programmer(damaged));assert not opens
  # A valid client approving damaged bytes still cannot bypass programmer signature.
  s=session();s.authenticate(P.auth_reply(s.hello(),damaged,keys/'client.pem'));denied(lambda:s.load_programmer(damaged));assert not opens
  s=session();s.authenticate(P.auth_reply(s.hello(),container,keys/'client.pem'));s.load_programmer(container)
  assert len(opens)==1 and s.perform('read',{'offset':3,'length':4})==b'\x03\x04\x05\x06';tests+=1
  denied(lambda:s.perform('__dict__',{}));denied(lambda:s.authenticate(reply));backend=s.backend;s.close();assert backend.closed
  denied(lambda:s.perform('read',{'offset':0,'length':1}))
  for blob in [b'',container[:23],container[:-1],container+b'x',P.PROGRAM.pack(b'VLPFM001',1,2**32-1,128)+bytes(64)]:denied(lambda blob=blob:P.unpack_programmer(blob,keys/'programmer-signing.pub.pem'))
  for field,value in [('board','wrong-board'),('abi',True),('payload_size',True),('payload_sha256','0'*64)]:
   changed=dict(manifest);changed[field]=value;raw=P.canonical(changed);body=P.PROGRAM.pack(b'VLPFM001',1,len(raw),len(elf))+raw+elf
   blob=body+P.ed25519_sign(P.PROGRAM_DOMAIN+body,keys/'programmer-signing.pem');denied(lambda blob=blob:P.unpack_programmer(blob,keys/'programmer-signing.pub.pem'))
  for region in [(-1,1,10),(0,0,10),(11,1,10),(9,2,10),(True,1,10),(0,2**63,2**63),(2**63-1,1,2**63-1)]:denied(lambda region=region:P.checked_region(*region))
  assert P.checked_region(0,16,16)==(0,16);tests+=1
  for blob in [b'{"op":1,"op":2}',b'{"x":NaN}',b'{"x":1.5}',b'[]',b'\xff',b' '*65537]:denied(lambda blob=blob:P.decode_json(blob))
  for kind,flags,sequence,size in [(1,0,0,65537),(2,0,0,1048577),(1,1,0,1),(3,0,0,1),(1,0,1,1)]:
   channel=Channel(P.FRAME.pack(b'VLPF',1,kind,flags,sequence,size));frames=P.Frames(channel);denied(frames.receive);assert channel.requests==[P.FRAME.size]
  output=Channel();P.Frames(output).send_json({'op':'status'});input_=Channel(bytes(output.output));assert P.Frames(input_).receive_json()=={'op':'status'};tests+=1
  replay=Channel(bytes(output.output)*2);f=P.Frames(replay);f.receive_json();denied(f.receive_json)
  for n in range(1000):
   blob=os.urandom(n%256)
   denied(lambda blob=blob:P.unpack_programmer(blob,keys/'programmer-signing.pub.pem'))
 result={'result':'PASS','cases':tests,'storage_factory_calls_before_both_gates':0,'authenticated_signed_programmer_positive':'PASS synthetic ELF/header only; not executed','post_disconnect':'PASS closed session cannot access backend','keys':'ephemeral, removed after test','hardware':'not accessed','crypto':'OpenSSL Ed25519; no custom crypto implementation'}
 print(json.dumps(result,indent=2))
if __name__=='__main__':main()
