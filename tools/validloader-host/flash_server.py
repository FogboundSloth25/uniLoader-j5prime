#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""USB-only allowlisted mode control and signed, resumable Flash service."""
import argparse
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import signal
import socket
import time
from flash_package import CHUNK, MAX_MANIFEST, ProtocolError, canonical, decode_json, digest, validate_manifest
from flash_store import atomic_json, read_json
from flash_runtime import Runtime

RUN = Path('/run/validloader')
HOST = '172.31.57.2'
PORT = 45874
stopping = False

class Controller:
    def __init__(self, runtime):
        self.runtime = runtime
        self.transaction = None
        self.progress = 0
        self.mode = 'splash'
        self.error = ''
        self.bypass_id = None
        self.boot_once = False

    def ui(self, mode, error=''):
        self.mode, self.error = mode, str(error).replace('\n', ' ')[:150]
        RUN.mkdir(mode=0o700, exist_ok=True, parents=True)
        temp = RUN / 'ui-state.new'
        temp.write_text(f'mode={mode}\nprogress={self.progress}\nerror={self.error}\n')
        os.replace(temp, RUN / 'ui-state')

    def status(self):
        try:
            native = dict(line.split('=', 1) for line in (RUN / 'service-status').read_text().splitlines() if '=' in line)
        except OSError:
            native = {}
        pending = (RUN / 'mode-request').exists() or (RUN / 'pfm-request').exists()
        pfm_ready = (self.mode == 'pfm' and not pending and native.get('state') == 'service' and
                     int(native.get('lab_pid', '0')) > 0 and (RUN / 'pfm-active').is_file() and
                     (RUN / 'pfm/network-ready').is_file())
        mode_ready = pfm_ready if self.mode == 'pfm' else (not pending and
                     not (RUN / 'pfm-active').exists() and native.get('state') == self.mode)
        return {'protocol': 1, 'mode': self.mode, 'progress': self.progress,
                'error': self.error, 'transaction': self.transaction,
                'modes': ['boot', 'flash', 'pfm'], 'storage_auth': 'PFM unchanged',
                'pfm_ready': pfm_ready, 'mode_ready': mode_ready}

    def busy(self):
        return (RUN / 'pfm-busy').exists()

    def change_mode(self, mode):
        if mode not in ['boot', 'flash', 'pfm', 'menu']:
            raise ProtocolError('Unknown mode')
        if self.busy():
            raise ProtocolError('Busy: PFM operation is in progress')
        self.runtime.detach()
        self.transaction = None
        if mode == 'boot':
            self.ui('boot-request')
            temp = RUN / 'mode-request.new'
            temp.write_text('boot\n'); os.replace(temp, RUN / 'mode-request')
            (RUN / 'action-ready').write_text('reboot-boot\n')
        else:
            self.progress = 0
            self.ui(mode)
            temp = RUN / 'mode-request.new'
            temp.write_text(mode + '\n'); os.replace(temp, RUN / 'mode-request')
        return self.status()

    def begin(self, value):
        if self.mode not in ['flash', 'receiving'] or self.busy():
            raise ProtocolError('Enter Flash Mode first')
        if set(value) not in [{'manifest', 'signature', 'kernel_only', 'erase_userdata'},
                              {'manifest', 'signature', 'kernel_only', 'erase_userdata', 'restart_committed'}]:
            raise ProtocolError('Invalid begin declaration')
        if type(value['kernel_only']) is not bool or type(value['erase_userdata']) is not bool:
            raise ProtocolError('Invalid installation flags')
        if type(value.get('restart_committed', False)) is not bool:
            raise ProtocolError('Invalid restart flag')
        if not isinstance(value['manifest'], str) or not isinstance(value['signature'], str):
            raise ProtocolError('Manifest and signature must be Base64 strings')
        raw = base64.b64decode(value['manifest'], validate=True)
        signature = base64.b64decode(value['signature'], validate=True)
        bypass = self.bypass_id == digest(raw)
        if not bypass and (RUN / 'signature-bypass-armed').exists():
            token = float((RUN / 'signature-bypass-armed').read_text())
            (RUN / 'signature-bypass-armed').unlink()
            if 0 <= time.monotonic() - token <= 60:
                self.bypass_id = digest(raw); bypass = True
        manifest = validate_manifest(raw, signature, self.runtime.key, bypass=bypass)
        if value['kernel_only'] and value['erase_userdata']:
            raise ProtocolError('Kernel-only update cannot format USERDATA')
        names = ['kernel', 'initramfs', 'dtb'] + ([] if value['kernel_only'] else ['rootfs'])
        needed = sum(manifest['components'][n]['size'] for n in names) + (64 << 20)
        from flash_runtime import SECTORS
        if needed > SECTORS * 512 - (256 << 20):
            raise ProtocolError('Package cannot fit USERDATA; no formatting performed')
        store = self.runtime.mount(writable=True, erase=value['erase_userdata'])
        try:
            result = store.begin(raw, signature, value['kernel_only'], bypass=bypass,
                                 restart_committed=value.get('restart_committed', False))
        except BaseException:
            self.runtime.detach(); raise
        self.transaction = result['id']; self.ui('receiving')
        return result

    def chunk(self, name, index, data):
        if not self.transaction:
            raise ProtocolError('Begin or resume the package first')
        store = self.runtime.store
        result = store.chunk(self.transaction, name, index, data)
        m = json.loads((store.directory(self.transaction) / 'manifest.json').read_bytes())
        done = sum(min(result['chunks'][n] * CHUNK, m['components'][n]['size']) for n in result['names'])
        total = sum(m['components'][n]['size'] for n in result['names'])
        self.progress = min(950, done * 950 // total)
        self.ui('receiving')
        return result

    def commit(self):
        if not self.transaction:
            raise ProtocolError('No transaction')
        self.ui('verifying')
        result = self.runtime.store.commit(self.transaction)
        self.progress = 1000; self.ui('done')
        self.runtime.detach()
        self.bypass_id = None
        return result

    def local_actions(self):
        path = RUN / 'local-request'
        if path.exists():
            command = path.read_text().strip(); path.unlink()
            try:
                if command == 'autoboot':
                    if self.runtime.installed():
                        self.runtime.boot(); self.ui('booting')
                    else:
                        self.runtime.detach(); self.ui('flash')
                elif command == 'handoff-failed':
                    self.ui('flash-error', 'Boot failed. Please flash Nura again.')
                else:
                    self.change_mode(command)
            except (OSError, ValueError, __import__('subprocess').SubprocessError) as e:
                self.ui('flash-error', str(e))
        if (RUN / 'action-ready').exists() and not (RUN / 'pfm-active').exists():
            (RUN / 'action-ready').unlink()
            try:
                self.runtime.request_boot()
            except (OSError, ValueError, __import__('subprocess').SubprocessError) as e:
                self.ui('flash-error', str(e))

def handler(controller):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.0'
        def log_message(self, *args):
            pass
        def setup(self):
            super().setup(); self.connection.settimeout(20)
        def reply(self, code, value):
            data = canonical(value)
            self.send_response(code); self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
        def body(self, maximum):
            lengths = self.headers.get_all('Content-Length', [])
            if len(lengths) != 1 or not lengths[0].isdigit() or self.headers.get('Transfer-Encoding'):
                raise ProtocolError('Exactly one bounded Content-Length is required')
            n = int(lengths[0])
            if n > maximum:
                raise ProtocolError('Request too large')
            data = self.rfile.read(n)
            if len(data) != n:
                raise ProtocolError('Short request')
            return data
        def do_GET(self):
            try:
                if self.path == '/v1/status':
                    self.reply(200, controller.status())
                elif self.path == '/v1/logs':
                    logs = {}
                    for name in ['service.log', 'init.log']:
                        path = RUN / name
                        if path.is_file() and not path.is_symlink():
                            with path.open('rb') as f:
                                f.seek(0, 2); f.seek(max(0, f.tell() - 16384))
                                logs[name] = f.read(16384).decode(errors='replace')
                    self.reply(200, {'logs': logs})
                elif self.path == '/v1/transaction' and controller.transaction:
                    self.reply(200, controller.runtime.store.status(controller.transaction))
                else:
                    self.reply(404, {'error': 'Unknown endpoint'})
            except (OSError, ValueError) as e:
                self.reply(409, {'error': str(e)[:250]})
        def do_POST(self):
            try:
                value = decode_json(self.body(MAX_MANIFEST * 2), maximum=MAX_MANIFEST * 2)
                if not isinstance(value, dict):
                    raise ProtocolError('Request must be a JSON object')
                if self.path == '/v1/mode' and set(value) == {'mode'}:
                    result = controller.change_mode(value['mode'])
                elif self.path == '/v1/begin':
                    result = controller.begin(value)
                elif self.path == '/v1/commit' and value == {}:
                    result = controller.commit()
                elif self.path == '/v1/factory-reset' and value == {'erase_user_data': True}:
                    if controller.mode != 'flash':
                        raise ProtocolError('Enter Flash Mode first')
                    result = controller.runtime.factory_reset()
                else:
                    raise ProtocolError('Unknown operation')
                self.reply(200, result)
            except (OSError, ValueError, __import__('subprocess').SubprocessError) as e:
                self.reply(409, {'error': str(e)[:250]})
        def do_PUT(self):
            try:
                parts = self.path.split('/')
                if len(parts) != 5 or parts[:3] != ['', 'v1', 'chunk'] or not parts[4].isdigit():
                    raise ProtocolError('Invalid chunk endpoint')
                self.reply(200, controller.chunk(parts[3], int(parts[4]), self.body(CHUNK)))
            except (OSError, ValueError) as e:
                self.reply(409, {'error': str(e)[:250]})
    return Handler

def main():
    global stopping
    p = argparse.ArgumentParser(description=__doc__); p.parse_args()
    os.umask(0o077)
    c = Controller(Runtime())
    server = HTTPServer((HOST, PORT), handler(c), bind_and_activate=False)
    server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b'vldusb0\0')
    server.server_bind(); server.server_activate(); server.timeout = .1
    signal.signal(signal.SIGTERM, lambda *a: globals().__setitem__('stopping', True))
    signal.signal(signal.SIGINT, lambda *a: globals().__setitem__('stopping', True))
    try:
        startup_error = None
        try:
            c.runtime.check_previous_attempt()
            c.boot_once = c.runtime.consume_boot_once()
        except ProtocolError as error:
            startup_error = str(error)
        except (OSError, ValueError, __import__('subprocess').SubprocessError):
            pass
        finally:
            c.runtime.detach()
        c.ui('flash-error' if startup_error else 'splash', startup_error or '')
        (RUN / 'control-ready').write_text('boot-once\n' if c.boot_once else 'normal\n')
        while not stopping:
            server.handle_request(); c.local_actions()
    finally:
        server.server_close(); c.runtime.detach()

if __name__ == '__main__':
    main()
