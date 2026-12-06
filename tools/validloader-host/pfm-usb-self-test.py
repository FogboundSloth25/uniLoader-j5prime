#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""USB session lifecycle regressions; fake USB, no handset or storage access."""
import json,types,unittest
from unittest.mock import patch
import pfm_usb as U
from pfm_protocol import ProtocolError

class USBTimeout(OSError):pass
class Endpoint:
 def __init__(self,address,events,reads=()):
  self.bEndpointAddress=address;self.bmAttributes=2;self.events=events;self.reads=list(reads)
 def read(self,size,timeout):
  self.events.append('drain')
  if not self.reads:raise USBTimeout()
  value=self.reads.pop(0)
  if isinstance(value,BaseException):raise value
  return value
 def write(self,data,timeout):self.events.append('write');return len(data)
class Interface(list):
 bInterfaceClass,bInterfaceSubClass,bInterfaceProtocol=U.INTERFACE
 bInterfaceNumber=3;bAlternateSetting=0
class Device:
 iProduct=1
 def __init__(self,events,reads=()):
  self.events=events;self.endpoint=Endpoint(129,events,reads)
  self.interface=Interface([self.endpoint,Endpoint(1,events)])
  self.start_error=None;self.reset_error=None
 def __iter__(self):return iter([[self.interface]])
 def set_interface_altsetting(self,**kwargs):
  assert kwargs=={'interface':3,'alternate_setting':0}
  self.events.append('reset')
  if self.reset_error:raise self.reset_error
 def ctrl_transfer(self,*args,**kwargs):
  self.events.append('start')
  if self.start_error:raise self.start_error
class FakePath:
 def __init__(self,path):self.path=str(path)
 def __truediv__(self,part):return FakePath(self.path+'/'+part)
 def is_dir(self):return True
 def read_text(self):return '1' if self.path.endswith('busnum') else '96'
class Lifecycle(unittest.TestCase):
 def setUp(self):
  self.events=[];self.dev=Device(self.events);self.claim_error=None;self.release_error=None
  core=types.ModuleType('usb.core');core.USBTimeoutError=USBTimeout;core.find=lambda **kw:self.dev
  util=types.ModuleType('usb.util');util.get_string=lambda *a:'validloader PFM'
  def claim(*a):
   self.events.append('claim')
   if self.claim_error:raise self.claim_error
  def release(*a):
   self.events.append('release')
   if self.release_error:raise self.release_error
  util.claim_interface=claim;util.release_interface=release;util.dispose_resources=lambda *a:self.events.append('dispose')
  package=types.ModuleType('usb');package.core=core;package.util=util
  self.stack=[patch.dict('sys.modules',{'usb':package,'usb.core':core,'usb.util':util}),patch.object(U,'Path',FakePath),patch.object(U.os,'access',return_value=True)]
  for p in self.stack:p.start()
 def tearDown(self):
  for p in reversed(self.stack):p.stop()
 def test_reset_precedes_start_and_first_client_write(self):
  stream=U.HostUSB('1-7');stream.write_all(b'ClientHello',1);stream.close();stream.close()
  self.assertEqual(self.events,['claim','reset','start','write','release','dispose'])
 def test_failed_start_releases_claim(self):
  self.dev.start_error=OSError('control pipe failed')
  with self.assertRaisesRegex(OSError,'control pipe'):U.HostUSB('1-7')
  self.assertEqual(self.events,['claim','reset','start','release','dispose'])
 def test_failed_reset_releases_claim_without_start_or_client_data(self):
  self.dev.reset_error=OSError('reset failed')
  with self.assertRaisesRegex(OSError,'reset failed'):U.HostUSB('1-7')
  self.assertEqual(self.events,['claim','reset','release','dispose'])
 def test_failed_claim_disposes_without_releasing_unowned_interface(self):
  self.claim_error=OSError('busy')
  with self.assertRaisesRegex(OSError,'busy'):U.HostUSB('1-7')
  self.assertEqual(self.events,['claim','dispose'])
 def test_missing_input_endpoint_refused_before_claim(self):
  self.dev.interface.pop(0)
  with self.assertRaisesRegex(ProtocolError,'each direction'):U.HostUSB('1-7')
  self.assertEqual(self.events,['dispose'])
 def test_interrupt_endpoint_refused_before_claim(self):
  self.dev.endpoint.bmAttributes=3
  with self.assertRaisesRegex(ProtocolError,'bulk transfers'):U.HostUSB('1-7')
  self.assertEqual(self.events,['dispose'])
 def test_dispose_even_if_release_fails(self):
  stream=U.HostUSB('1-7');self.release_error=OSError('disconnected')
  with self.assertRaisesRegex(OSError,'disconnected'):stream.close()
  stream.close();self.assertEqual(self.events[-2:],['release','dispose'])

if __name__=='__main__':
 suite=unittest.defaultTestLoader.loadTestsFromTestCase(Lifecycle)
 result=unittest.TextTestRunner(verbosity=2).run(suite)
 print(json.dumps({'result':'PASS' if result.wasSuccessful() else 'FAIL','count':result.testsRun,'boundary':'Fake USB enumeration/endpoints; lifecycle only, no physical USB or MMC'}))
 raise SystemExit(0 if result.wasSuccessful() else 1)
