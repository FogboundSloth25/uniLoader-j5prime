# SPDX-License-Identifier: GPL-2.0-only
"""PFM wire/container/auth core. No storage path is opened by this module."""
from pathlib import Path
import base64,hashlib,hmac,json,os,re,struct,subprocess,tempfile
VERSION=1
BOARD='samsung,on5xelte'
MAX_JSON=65536
MAX_DATA=1048576
MAX_PROGRAMMER=4*1024*1024
MAX_MANIFEST=16384
FRAME=struct.Struct('>4sBBHQI')
PROGRAM=struct.Struct('<8sIIQ')
AUTH_DOMAIN=b'validloader-pfm-client-auth-v1\0'
PROGRAM_DOMAIN=b'validloader-pfm-programmer-v1\0'
HEX64=re.compile(r'[0-9a-f]{64}\Z')
class ProtocolError(ValueError):pass

def canonical(value):
 try:return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')
 except (TypeError,ValueError,RecursionError) as exc:raise ProtocolError('Invalid JSON value')from exc

def decode_json(data, *, maximum=MAX_JSON):
 if len(data)>maximum:raise ProtocolError('JSON frame too large')
 def pairs(items):
  out={}
  for key,value in items:
   if key in out:raise ProtocolError('Duplicate JSON key')
   out[key]=value
  return out
 def noninteger(value):raise ProtocolError('Noninteger JSON number')
 try:value=json.loads(data.decode('ascii'),object_pairs_hook=pairs,parse_constant=noninteger,parse_float=noninteger)
 except (ValueError,UnicodeError,RecursionError)as exc:raise ProtocolError('Invalid JSON record')from exc
 if not isinstance(value,dict):raise ProtocolError('JSON record must be an object')
 return value

def ed25519_sign(data,key):
 with tempfile.TemporaryDirectory(prefix='pfm-sign-')as tmp:
  message=Path(tmp)/'message';message.write_bytes(data)
  p=subprocess.run(['openssl','pkeyutl','-sign','-rawin','-inkey',str(key),'-in',str(message)],capture_output=True,timeout=15)
  if p.returncode or len(p.stdout)!=64:raise ProtocolError('Ed25519 signing failed')
  return p.stdout

def ed25519_verify(data,signature,key):
 if len(signature)!=64:raise ProtocolError('Invalid Ed25519 signature size')
 with tempfile.TemporaryDirectory(prefix='pfm-verify-')as tmp:
  message=Path(tmp)/'message';sig=Path(tmp)/'signature';message.write_bytes(data);sig.write_bytes(signature)
  p=subprocess.run(['openssl','pkeyutl','-verify','-rawin','-pubin','-inkey',str(key),'-in',str(message),'-sigfile',str(sig)],capture_output=True,timeout=15)
  if p.returncode:raise ProtocolError('Signature verification failed')

def sha(data):return hashlib.sha256(data).hexdigest()

def checked_region(offset,length,total):
 if any(type(v)is not int for v in [offset,length,total]):raise ProtocolError('Region fields must be integers')
 if min(offset,length,total)<0 or length==0 or max(offset,length,total)>2**63-1:raise ProtocolError('Invalid region range')
 if offset>total or length>total-offset:raise ProtocolError('Region exceeds device bounds')
 return offset,length

def check_elf(payload):
 if len(payload)<64 or payload[:7]!=b'\x7fELF\x02\x01\x01':raise ProtocolError('Programmer must be ELF64 little-endian')
 kind,machine,version=struct.unpack_from('<HHI',payload,16)
 if kind not in [2,3]or machine!=183 or version!=1:raise ProtocolError('Programmer is not an AArch64 executable')

def pack_programmer(payload,signing_key):
 if not 64<=len(payload)<=MAX_PROGRAMMER:raise ProtocolError('Programmer payload size out of range')
 check_elf(payload)
 manifest={'board':BOARD,'arch':'linux-aarch64','abi':1,'payload_sha256':sha(payload),'payload_size':len(payload)}
 raw=canonical(manifest);body=PROGRAM.pack(b'VLPFM001',VERSION,len(raw),len(payload))+raw+payload
 return body+ed25519_sign(PROGRAM_DOMAIN+body,signing_key)

def unpack_programmer(container,public_key):
 if not PROGRAM.size+64<=len(container)<=PROGRAM.size+MAX_MANIFEST+MAX_PROGRAMMER+64:raise ProtocolError('Programmer container size out of range')
 magic,version,manifest_size,payload_size=PROGRAM.unpack_from(container)
 if magic!=b'VLPFM001'or version!=VERSION or not 1<=manifest_size<=MAX_MANIFEST or not 64<=payload_size<=MAX_PROGRAMMER:raise ProtocolError('Invalid programmer header')
 if len(container)!=PROGRAM.size+manifest_size+payload_size+64:raise ProtocolError('Truncated or trailing programmer data')
 manifest_raw=container[PROGRAM.size:PROGRAM.size+manifest_size];manifest=decode_json(manifest_raw)
 if canonical(manifest)!=manifest_raw:raise ProtocolError('Programmer manifest is not canonical')
 if set(manifest)!={'board','arch','abi','payload_sha256','payload_size'}:raise ProtocolError('Unexpected programmer manifest fields')
 if manifest['board']!=BOARD or manifest['arch']!='linux-aarch64'or type(manifest['abi'])is not int or manifest['abi']!=1:raise ProtocolError('Wrong programmer platform or ABI')
 payload=container[PROGRAM.size+manifest_size:-64];check_elf(payload)
 if type(manifest['payload_size'])is not int or manifest['payload_size']!=len(payload)or manifest['payload_sha256']!=sha(payload):raise ProtocolError('Programmer payload hash/size mismatch')
 ed25519_verify(PROGRAM_DOMAIN+container[:-64],container[-64:],public_key)
 return manifest,payload

class Frames:
 def __init__(self,channel):self.channel=channel;self.tx=0;self.rx=0
 def send(self,kind,data):
  limit=MAX_JSON if kind==1 else MAX_DATA if kind==2 else 0
  if not limit or len(data)>limit or self.tx>=2**64:raise ProtocolError('Invalid outbound frame')
  self.channel.write_all(FRAME.pack(b'VLPF',VERSION,kind,0,self.tx,len(data))+data);self.tx+=1
 def receive(self):
  raw=self.channel.read_exact(FRAME.size)
  magic,version,kind,flags,sequence,size=FRAME.unpack(raw)
  limit=MAX_JSON if kind==1 else MAX_DATA if kind==2 else 0
  if magic!=b'VLPF'or version!=VERSION or flags or sequence!=self.rx or not limit or size>limit:raise ProtocolError('Invalid frame header/sequence/length')
  data=self.channel.read_exact(size);self.rx+=1;return kind,data
 def send_json(self,value):self.send(1,canonical(value))
 def receive_json(self):
  kind,data=self.receive()
  if kind!=1:raise ProtocolError('Expected a JSON frame')
  return decode_json(data)

class Session:
 """Authentication/programmer gate. backend_factory is invoked only after both gates."""
 def __init__(self,client_key,programmer_key,device_fingerprint,build,backend_factory):
  if not HEX64.fullmatch(device_fingerprint):raise ProtocolError('Invalid device identity')
  self.client_key=Path(client_key);self.programmer_key=Path(programmer_key);self.backend_factory=backend_factory
  self.challenge={'version':VERSION,'board':BOARD,'device_nonce':os.urandom(32).hex(),'device_identity':device_fingerprint,'build':build}
  self.state='CHALLENGE';self.expected_programmer=None;self.backend=None
 def hello(self):
  if self.state!='CHALLENGE':raise ProtocolError('Challenge is no longer available')
  return dict(self.challenge)
 def authenticate(self,reply):
  if self.state!='CHALLENGE':raise ProtocolError('Authentication state invalid')
  self.state='CLOSED' # Any failed reply consumes this nonce permanently.
  if not isinstance(reply,dict)or set(reply)!={'challenge','client_nonce','programmer_sha256','signature'}:raise ProtocolError('Invalid authorization record')
  if canonical(reply['challenge'])!=canonical(self.challenge):raise ProtocolError('Wrong or replayed challenge')
  for key in ['client_nonce','programmer_sha256']:
   if not isinstance(reply[key],str)or not HEX64.fullmatch(reply[key]):raise ProtocolError('Invalid authorization hash/nonce')
  signature=reply['signature']
  if not isinstance(signature,str)or len(signature)!=88:raise ProtocolError('Invalid signature encoding')
  try:signature=base64.b64decode(signature,validate=True)
  except ValueError as exc:raise ProtocolError('Invalid signature encoding')from exc
  body={key:value for key,value in reply.items()if key!='signature'}
  ed25519_verify(AUTH_DOMAIN+canonical(body),signature,self.client_key)
  self.expected_programmer=reply['programmer_sha256'];self.state='AUTHENTICATED'
 def load_programmer(self,container):
  if self.state!='AUTHENTICATED':raise ProtocolError('Programmer requires authorized session')
  self.state='CLOSED'
  if not hmac.compare_digest(sha(container),self.expected_programmer):raise ProtocolError('Programmer differs from authorized hash')
  manifest,payload=unpack_programmer(container,self.programmer_key)
  backend=self.backend_factory(payload,manifest)
  self.backend=backend;self.state='READY';return manifest
 def perform(self,operation,arguments):
  if self.state!='READY'or self.backend is None:raise ProtocolError('Storage is locked')
  if operation not in ['info','partitions','read','write','hash','flush','status','reboot']:raise ProtocolError('Unknown operation')
  if not isinstance(arguments,dict):raise ProtocolError('Invalid operation arguments')
  return self.backend.command(operation,arguments)
 def close(self):
  self.state='CLOSED';self.expected_programmer=None
  if self.backend is not None:self.backend.close();self.backend=None
  self.challenge={}

def auth_reply(challenge,programmer,client_key):
 body={'challenge':challenge,'client_nonce':os.urandom(32).hex(),'programmer_sha256':sha(programmer)}
 return {**body,'signature':base64.b64encode(ed25519_sign(AUTH_DOMAIN+canonical(body),client_key)).decode('ascii')}
