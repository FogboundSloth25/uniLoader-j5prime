#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the actual HTTP handler against disposable regular-file storage."""
from pathlib import Path
import base64
import http.client
from http.server import HTTPServer
import json
import os
import struct
import subprocess
import tempfile
import threading
from unittest.mock import patch
from types import SimpleNamespace
import flash_server as server
from flash_package import CHUNK, DOMAIN, Package, build, canonical
from pfm_protocol import ed25519_sign
from flash_store import Store

def main():
    with tempfile.TemporaryDirectory(prefix='flash-http-') as tmp:
        root = Path(tmp); server.RUN = root / 'run'; server.RUN.mkdir()
        key, pub = root / 'key', root / 'pub'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', key], check=True, capture_output=True)
        subprocess.run(['openssl', 'pkey', '-in', key, '-pubout', '-out', pub], check=True, capture_output=True)
        class Runtime:
            def __init__(self):
                self.key = pub; self.store = Store(root / 'userdata/nura', pub, guard=lambda: None)
            def mount(self, writable=False, erase=False):
                assert not erase
                if self.store.lock is None:
                    self.store.acquire()
                return self.store
            def detach(self):
                self.store.release()
            def factory_reset(self):
                self.mount(True)
                try:
                    return self.store.factory_reset()
                finally:
                    self.detach()
        controller = server.Controller(Runtime()); controller.ui('menu')
        listener = HTTPServer(('127.0.0.1', 0), server.handler(controller))
        thread = threading.Thread(target=listener.serve_forever, daemon=True); thread.start()
        def request(method, path, data=None, binary=False):
            c = http.client.HTTPConnection('127.0.0.1', listener.server_port, timeout=5)
            body = data if binary else json.dumps(data).encode() if data is not None else None
            c.request(method, '/v1/' + path, body=body)
            response = c.getresponse(); value = json.loads(response.read()); code = response.status; c.close()
            return code, value
        try:
            assert request('GET', 'status')[1]['mode'] == 'menu'
            assert request('POST', 'mode', {'mode': 'pfm'})[1]['pfm_ready'] is False
            (server.RUN / 'pfm').mkdir()
            (server.RUN / 'pfm/network-ready').touch()
            assert request('GET', 'status')[1]['pfm_ready'] is False
            (server.RUN / 'service-status').write_text('state=service\nlab_pid=123\n')
            (server.RUN / 'mode-request').unlink()
            assert request('GET', 'status')[1]['pfm_ready'] is False
            (server.RUN / 'pfm-active').touch()
            assert request('GET', 'status')[1]['mode_ready'] is True
            (server.RUN / 'pfm-active').unlink()
            assert request('GET', 'status')[1]['pfm_ready'] is False
            assert request('POST', 'mode', {'mode': 'flash'})[0] == 200
            assert request('GET', 'status')[1]['mode_ready'] is False
            (server.RUN / 'service-status').write_text('state=flash\nlab_pid=0\n')
            (server.RUN / 'mode-request').unlink()
            assert request('GET', 'status')[1]['mode_ready'] is True
            assert request('POST', 'mode', {'mode': 'shell'})[0] == 409
            assert request('POST', 'mode', ['mode'])[0] == 409
            assert request('GET', '../etc/shadow')[0] == 404
            assert request('POST', 'factory-reset', {'erase_user_data': False})[0] == 409
            inputs = {n: root / n for n in ['kernel', 'initramfs', 'dtb', 'rootfs']}
            inputs['kernel'].write_bytes(bytes(56) + b'ARM\x64' + bytes(4))
            inputs['initramfs'].write_bytes(b'fixture')
            inputs['dtb'].write_bytes(b'\xd0\x0d\xfe\xed' + struct.pack('>I', 40) + bytes(32))
            blob = bytearray(8192); blob[1080:1082] = b'\x53\xef'; inputs['rootfs'].write_bytes(blob)
            build(root / 'package.zip', 'http-fixture', inputs, key, {})
            package = Package(root / 'package.zip', pub)
            large = json.loads(package.raw)
            large['components']['rootfs']['size'] = 8 << 30
            large['components']['rootfs']['chunks'] = ['a' * 64] * ((8 << 30) // CHUNK)
            large_raw = canonical(large)
            large_begin = {'manifest': base64.b64encode(large_raw).decode(),
                           'signature': base64.b64encode(ed25519_sign(DOMAIN + large_raw, key)).decode(),
                           'kernel_only': False, 'erase_userdata': False}
            assert len(json.dumps(large_begin)) > 65536
            # BEGIN writes only its journal. Model phone-sized capacity for
            # this metadata test even when the CI temporary filesystem is small.
            with patch('flash_store.shutil.disk_usage', return_value=SimpleNamespace(free=16 << 30)):
                code, large_result = request('POST', 'begin', large_begin)
            assert code == 200 and large_result['state'] == 'receiving', large_result
            assert request('POST', 'mode', {'mode': 'flash'})[0] == 200
            begin = {'manifest': base64.b64encode(package.raw).decode(), 'signature': base64.b64encode(package.signature).decode(),
                     'kernel_only': False, 'erase_userdata': False}
            assert request('POST', 'begin', {**begin, 'kernel_only': True, 'erase_userdata': True})[0] == 409
            assert request('POST', 'begin', {**begin, 'restart_committed': 1})[0] == 409
            assert request('POST', 'begin', {**begin, 'manifest': 7})[0] == 409
            code, result = request('POST', 'begin', begin); assert code == 200, result
            for name in result['names']:
                for index, chunk in package.chunks(name):
                    code, result = request('PUT', 'chunk/' + name + '/' + str(index), chunk, binary=True)
                    assert code == 200, result
            code, result = request('POST', 'commit', {}); assert code == 200 and result['state'] == 'committed', result
            assert request('GET', 'status')[1]['progress'] == 1000
            assert request('POST', 'mode', {'mode': 'flash'})[0] == 200
            assert request('POST', 'factory-reset', {'erase_user_data': True})[1]['system_preserved']
            package.close()
            print(json.dumps({'result': 'PASS', 'checks': 22, 'transport': 'actual HTTP over loopback including signed 8 GiB manifest',
                              'storage': 'temporary regular files', 'USB_hardware': 'not tested'}))
        finally:
            listener.shutdown(); listener.server_close(); thread.join(timeout=3)
            controller.runtime.detach()

if __name__ == '__main__':
    main()
