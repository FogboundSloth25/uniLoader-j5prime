# SPDX-License-Identifier: GPL-2.0-only
"""TLS 1.3 MemoryBIO transport. Client key attestation is handled by pfm_protocol."""
import hashlib,ssl,time
from pfm_protocol import ProtocolError
ALPN='validloader-pfm/1'
def client_context(cafile):
 context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
 context.minimum_version=context.maximum_version=ssl.TLSVersion.TLSv1_3
 context.load_verify_locations(cafile=str(cafile))
 context.verify_mode=ssl.CERT_REQUIRED;context.check_hostname=True
 context.set_alpn_protocols([ALPN])
 return context

def server_context(certificate,private_key):
 context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
 context.minimum_version=context.maximum_version=ssl.TLSVersion.TLSv1_3
 context.load_cert_chain(str(certificate),str(private_key))
 # Client authorization is a signed nonce with a pinned raw Ed25519 key.
 # Do not depend on an unqualified phone RTC for client X.509 validation.
 context.verify_mode=ssl.CERT_NONE
 context.set_alpn_protocols([ALPN])
 return context

class TLSChannel:
 """transport.read(size,timeout), write_all(data,timeout), close() form the raw stream."""
 def __init__(self,transport,context,server=False,expected_peer=None,timeout=15):
  self.transport=transport;self.timeout=timeout;self.incoming=ssl.MemoryBIO();self.outgoing=ssl.MemoryBIO();self.closed=False
  self.ssl=context.wrap_bio(self.incoming,self.outgoing,server_side=server,server_hostname=None if server else 'validloader-pfm')
  self.expected_peer=expected_peer;self.server=server;self.authenticated_channel=False
 def remaining(self,deadline):
  left=deadline-time.monotonic()
  if left<=0:raise TimeoutError('PFM TLS operation timed out')
  return left
 def flush(self,deadline):
  while self.outgoing.pending:
   self.transport.write_all(self.outgoing.read(min(self.outgoing.pending,16384)),self.remaining(deadline))
 def drive(self,method,deadline,*args):
  if self.closed:raise ProtocolError('TLS channel closed')
  while True:
   try:
    result=method(*args);self.flush(deadline);return result
   except ssl.SSLWantReadError:
    self.flush(deadline);data=self.transport.read(16384,self.remaining(deadline))
    if not data:raise ProtocolError('TLS peer disconnected')
    self.incoming.write(data)
   except ssl.SSLWantWriteError:
    if not self.outgoing.pending:raise ProtocolError('TLS write made no progress')
    self.flush(deadline)
 def handshake(self):
  self.drive(self.ssl.do_handshake,time.monotonic()+self.timeout)
  if self.ssl.version()!='TLSv1.3'or self.ssl.selected_alpn_protocol()!=ALPN:raise ProtocolError('Wrong PFM TLS protocol')
  if not self.server:
   certificate=self.ssl.getpeercert(binary_form=True)
   if not certificate:raise ProtocolError('Missing device certificate')
   if not self.expected_peer or hashlib.sha256(certificate).hexdigest()!=self.expected_peer:raise ProtocolError('Wrong pinned device identity')
  self.authenticated_channel=True
 def peer_identity(self):
  if not self.authenticated_channel or self.server:raise ProtocolError('Peer identity unavailable')
  return hashlib.sha256(self.ssl.getpeercert(binary_form=True)).hexdigest()
 def write_all(self,data):
  if not self.authenticated_channel:raise ProtocolError('TLS handshake required')
  deadline=time.monotonic()+self.timeout;offset=0
  while offset<len(data):
   n=self.drive(self.ssl.write,deadline,data[offset:offset+16384])
   if n<=0:raise ProtocolError('TLS write made no progress')
   offset+=n
 def read_exact(self,size):
  if not self.authenticated_channel or not 0<=size<=1048576:raise ProtocolError('Invalid TLS application read')
  deadline=time.monotonic()+self.timeout;result=bytearray()
  while len(result)<size:
   data=self.drive(self.ssl.read,deadline,min(size-len(result),16384))
   if not data:raise ProtocolError('TLS peer closed mid-frame')
   result.extend(data)
  return bytes(result)
 def close(self):
  if not self.closed:self.closed=True;self.authenticated_channel=False;self.transport.close()
