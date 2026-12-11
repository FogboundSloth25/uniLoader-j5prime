#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actual OS HTTP handler; all system/reboot effects are isolated mocks."""
from pathlib import Path
import http.client
from http.server import HTTPServer
import importlib.util
import json
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('nura_usb_fixture', ROOT / 'experiments/on5xelte-service/nura-usb.py')
usb = importlib.util.module_from_spec(spec); spec.loader.exec_module(usb)

def main():
    reboot = []
    class Timer:
        def __init__(self, delay, callback): reboot.append((delay, callback))
        def start(self): pass
    with patch.object(usb, 'status', return_value={'environment': 'nura', 'mode': 'boot'}), \
         patch.object(usb, 'output', return_value='fixture log'), \
         patch.object(usb, 'diagnostics', return_value={'cpu_policies': {}, 'fastfetch_installed': True,
                                                        'shell_readiness': {'greetd': {'available': True}},
                                                        'graphical_session': {'available': True, 'ready': True}}), \
         patch.object(usb.threading, 'Timer', Timer):
        server = HTTPServer(('127.0.0.1', 0), usb.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        def call(method, path, value=None):
            c = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
            c.request(method, path, json.dumps(value) if value is not None else None)
            r = c.getresponse(); result = r.status, json.loads(r.read()); c.close(); return result
        try:
            assert call('GET', '/v1/status')[1]['environment'] == 'nura'
            assert call('GET', '/v1/logs')[1]['logs']['kernel'] == 'fixture log'
            assert call('GET', '/v1/diagnostics')[1]['fastfetch_installed'] is True
            assert call('GET', '/v1/diagnostics')[1]['shell_readiness']['greetd']['available'] is True
            assert call('GET', '/v1/diagnostics')[1]['graphical_session']['ready'] is True
            assert call('GET', '/v1/diagnostics?path=/etc/shadow')[0] == 404
            assert call('GET', '/etc/shadow')[0] == 404
            for value in [{'mode': 'shell'}, {'mode': 'flash', 'path': '/dev/mmcblk0'}, [], {'mode': 1}]:
                assert call('POST', '/v1/mode', value)[0] == 409
            assert call('POST', '/v1/read', {'mode': 'flash'})[0] == 409
            assert call('POST', '/v1/mode', {'mode': 'boot'})[0] == 200 and not reboot
            result = call('POST', '/v1/mode', {'mode': 'pfm'})
            assert result[0] == 200 and result[1]['reboot_to_loader'] and len(reboot) == 1
            assert call('POST', '/v1/mode', {'mode': 'flash'})[0] == 409 and len(reboot) == 1
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=3)
    print(json.dumps({'result': 'PASS', 'checks': 13,
                      'scope': 'actual localhost HTTP; no real systemctl, reboot, USB or storage operation'}))

if __name__ == '__main__':
    main()
