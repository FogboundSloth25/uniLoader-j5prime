#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Connector selection and listener ownership; no hardware or storage access."""
import json,socket,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import pfm_network as N
from pfm_protocol import ProtocolError

class Network(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
  (self.root/'1-7').mkdir();(self.root/'1-7/product').write_text('validloader PFM\n')
  (self.root/'1-7:1.0/net/enp0s20f0u7').mkdir(parents=True)
 def tearDown(self):self.tmp.cleanup()
 def test_selects_only_named_physical_usb_connector(self):
  (self.root/'1-8:1.0/net/other').mkdir(parents=True)
  self.assertEqual(N.physical_netdev('1-7',self.root),'enp0s20f0u7')
  self.assertEqual(N.detect_transport('1-7',self.root),'usb-ecm')
 def test_auto_identifies_legacy_bulk_without_attempting_network_fallback(self):
  (self.root/'1-7:1.0/net/enp0s20f0u7').rmdir()
  self.assertEqual(N.detect_transport('1-7',self.root),'bulk')
 def test_rejects_path_and_glob_injection(self):
  for value in ['../1-7','1-*','1-7/../1-8']:
   with self.assertRaisesRegex(ProtocolError,'Invalid physical'):N.physical_netdev(value,self.root)
 def test_rejects_ssh_gadget_even_on_same_connector(self):
  (self.root/'1-7/product').write_text('SM-G570F validloader USB SSH')
  with self.assertRaisesRegex(ProtocolError,'not PFM'):N.physical_netdev('1-7',self.root)
 def test_rejects_ambiguous_network_functions(self):
  (self.root/'1-7:1.1/net/second').mkdir(parents=True)
  with self.assertRaisesRegex(ProtocolError,'one network interface'):N.physical_netdev('1-7',self.root)
 def test_listener_binds_only_usb_device_address_and_interface(self):
  sock=Mock()
  with patch.object(N.socket,'socket',return_value=sock):listener=N.USBNetworkListener()
  sock.setsockopt.assert_any_call(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,b'vldusb0\0')
  sock.bind.assert_called_once_with(('172.31.57.2',45873));listener.close();sock.close.assert_called_once()
 def test_listener_bind_failure_releases_socket(self):
  sock=Mock();sock.bind.side_effect=OSError('address unavailable')
  with patch.object(N.socket,'socket',return_value=sock):
   with self.assertRaisesRegex(OSError,'address unavailable'):N.USBNetworkListener()
  sock.close.assert_called_once()
 def test_listener_discards_non_usb_peer_before_tls_or_storage(self):
  sock=Mock();wrong=Mock();right=Mock();sock.accept.side_effect=[(wrong,('192.168.31.1',9999)),(right,(N.HOST,10000))]
  with patch.object(N.socket,'socket',return_value=sock):listener=N.USBNetworkListener()
  raw=listener.accept();wrong.close.assert_called_once();self.assertIs(raw.s,right);raw.close();listener.close()
 def test_listener_stop_does_not_accept_a_connection(self):
  sock=Mock()
  with patch.object(N.socket,'socket',return_value=sock):listener=N.USBNetworkListener()
  with self.assertRaises(InterruptedError):listener.accept(lambda:True)
  sock.accept.assert_not_called();listener.close()

if __name__=='__main__':
 result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Network))
 print(json.dumps({'result':'PASS' if result.wasSuccessful() else 'FAIL','count':result.testsRun,'boundary':'Mock sockets/sysfs; real TLS and byte-stream IO run in integration suite'}))
 raise SystemExit(0 if result.wasSuccessful() else 1)
