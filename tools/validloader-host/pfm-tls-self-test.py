#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise real TLS/OpenSSL and PFM gates over fragmented in-memory byte streams."""
from pathlib import Path
import hashlib,json,queue,ssl,struct,subprocess,sys,tempfile,threading
sys.path.insert(0,str(Path(__file__).resolve().parent))
import pfm_protocol as P
import pfm_tls as T
class Stream:
 def __init__(self):self.incoming=queue.Queue();self.pending=b'';self.other=None;self.closed=False
 def read(self,size,timeout):
  if not self.pending:
   item=self.incoming.get(timeout=timeout)
   if item is None:return b''
   self.pending=item
  result,self.pending=self.pending[:size],self.pending[size:];return result
 def write_all(self,data,timeout):
  if self.closed:raise P.ProtocolError('Closed test stream')
  # Fragment TLS records across non-packet boundaries, including single bytes.
  at=0
  while at<len(data):
   n=min((at%97)+1,len(data)-at);self.other.incoming.put(data[at:at+n],timeout=timeout);at+=n
 def close(self):
  if not self.closed:self.closed=True;self.other.incoming.put(None)
def pair():
 a,b=Stream(),Stream();a.other=b;b.other=a;return a,b
class Backend:
 def __init__(self,payload,manifest):self.closed=False
 def command(self,op,args):
  if op!='read':raise P.ProtocolError('Test backend read only')
  offset,length=P.checked_region(args['offset'],args['length'],16)
  return bytes(range(16))[offset:offset+length]
 def close(self):self.closed=True

def main():
 results={}
 with tempfile.TemporaryDirectory(prefix='pfm-tls-contract-')as tmp:
  d=Path(tmp);keys=d/'keys';subprocess.run([sys.executable,str(Path(__file__).with_name('validloader-pfm-keys.py')),'--out',str(keys)],check=True,capture_output=True)
  wrong=d/'wrong.pem';subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',str(wrong)],check=True,capture_output=True)
  cert=ssl.PEM_cert_to_DER_cert((keys/'device-tls.crt').read_text());identity=hashlib.sha256(cert).hexdigest()
  elf=bytearray(128);elf[:7]=b'\x7fELF\x02\x01\x01';struct.pack_into('<HHI',elf,16,2,183,1);program=P.pack_programmer(bytes(elf),keys/'programmer-signing.pem')
  for mode in ['positive','wrong-client-key','wrong-device-pin']:
   opened=[];server_error=[];a,b=pair()
   def backend(payload,manifest):opened.append(True);return Backend(payload,manifest)
   def server():
    channel=None;session=None
    try:
     channel=T.TLSChannel(a,T.server_context(keys/'device-tls.crt',keys/'device-tls.key'),server=True,timeout=5);channel.handshake();frames=P.Frames(channel)
     session=P.Session(keys/'client.pub.pem',keys/'programmer-signing.pub.pem',identity,'test',backend)
     frames.send_json(session.hello());session.authenticate(frames.receive_json());frames.send_json({'authorized':True})
     kind,data=frames.receive();assert kind==2;session.load_programmer(data);frames.send_json({'ready':True})
     request=frames.receive_json();frames.send(2,session.perform(request['op'],request['arguments']))
    except Exception as error:server_error.append(type(error).__name__)
    finally:
     if session:session.close()
     if channel:channel.close()
   thread=threading.Thread(target=server,daemon=True);thread.start();client=None;error=None
   try:
    client=T.TLSChannel(b,T.client_context(keys/'tls-ca.crt'),expected_peer='0'*64 if mode=='wrong-device-pin'else identity,timeout=5);client.handshake()
    frames=P.Frames(client);challenge=frames.receive_json();assert challenge['device_identity']==client.peer_identity()
    frames.send_json(P.auth_reply(challenge,program,wrong if mode=='wrong-client-key'else keys/'client.pem'))
    assert frames.receive_json()=={'authorized':True};frames.send(2,program);assert frames.receive_json()=={'ready':True}
    frames.send_json({'op':'read','arguments':{'offset':3,'length':4}});kind,data=frames.receive();assert kind==2 and data==b'\x03\x04\x05\x06'
   except Exception as exc:error=type(exc).__name__
   finally:
    if client:client.close()
    thread.join(timeout=8);assert not thread.is_alive(),'Test transport thread did not exit'
   if mode=='positive':assert error is None and not server_error and len(opened)==1,(error,server_error,opened)
   else:assert error is not None and not opened,(mode,error,server_error,opened)
   results[mode]={'result':'PASS','backend_opened':len(opened),'client_error':error,'server_errors':server_error}
 print(json.dumps({'result':'PASS','transport':'Real TLS1.3/OpenSSL over fragmented memory streams; not USB hardware','cases':results,'ephemeral_keys_removed':True},indent=2))
if __name__=='__main__':main()
