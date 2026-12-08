#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""USB-only OS status and return-to-loader control. No shell or storage API."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import socket
import stat
import subprocess
import threading

reboot_pending = False

def output(command, limit=65536):
    p = subprocess.run(command, capture_output=True, text=True, timeout=10)
    return (p.stdout + p.stderr)[-limit:]

def status():
    names = set()
    for path in Path('/proc').glob('[0-9]*/comm'):
        try:
            names.add(path.read_text().strip())
        except OSError:
            pass
    sockets = []
    for path in Path('/run/user').glob('*/wayland-*'):
        try:
            sockets.append(stat.S_ISSOCK(path.stat().st_mode))
        except OSError:
            pass
    ready = ('phoc' in names and bool(names & {'phosh', 'phrog'}) and any(sockets)
             and any(Path('/dev/dri').glob('card*')))
    return {'protocol': 1, 'environment': 'nura', 'mode': 'boot', 'mode_ready': True,
            'pfm_ready': False, 'modes': ['boot', 'flash', 'pfm'], 'error': '',
            'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            'hostname': socket.gethostname(), 'processor': 'Samsung Exynos 7570',
            'cpus_online': Path('/sys/devices/system/cpu/online').read_text().strip(),
            'graphical_ready': ready, 'reboot_pending': reboot_pending}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, value):
        data = json.dumps(value).encode()
        self.send_response(code); self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)

    def do_GET(self):
        try:
            if self.path == '/v1/status':
                self.reply(200, status())
            elif self.path == '/v1/logs':
                self.reply(200, {'logs': {'journal': output(['journalctl', '-b', '-n', '250', '--no-pager']),
                                         'kernel': output(['dmesg'])}})
            else:
                self.reply(404, {'error': 'Unknown endpoint'})
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            self.reply(409, {'error': str(e)[:250]})

    def do_POST(self):
        global reboot_pending
        try:
            size = int(self.headers.get('Content-Length', '-1'))
            if self.path != '/v1/mode' or not 0 < size <= 256:
                raise ValueError('Only bounded mode requests are supported')
            value = json.loads(self.rfile.read(size))
            if not isinstance(value, dict) or set(value) != {'mode'} or value['mode'] not in ['boot', 'flash', 'pfm']:
                raise ValueError('Invalid mode')
            if value['mode'] == 'boot':
                self.reply(200, status()); return
            if reboot_pending:
                raise ValueError('Return to loader already in progress')
            reboot_pending = True
            self.reply(200, {**status(), 'reboot_to_loader': True, 'requested_mode': value['mode']})
            # The host waits for the loader's new control service and requests
            # Flash/PFM there. No unauthenticated raw-storage access is added.
            timer = threading.Timer(.5, lambda: subprocess.run(['systemctl', '--no-block', 'reboot'], check=True))
            timer.daemon = True; timer.start()
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            self.reply(409, {'error': str(e)[:250]})

def main():
    server = HTTPServer(('172.31.57.2', 45874), Handler, bind_and_activate=False)
    server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b'vldusb0\0')
    server.server_bind(); server.server_activate(); server.serve_forever()

if __name__ == '__main__':
    main()
