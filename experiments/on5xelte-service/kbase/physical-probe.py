#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""RAM-only phone probe. Fixed observations/actions; no shell/storage endpoint."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

LOCK = threading.Lock()
STATE = {'stage': 'starting', 'environment': 'gpu-probe', 'error': '', 'tests': {}}
ROOT = Path('/opt/mali32')


def read(path, maximum=32768):
    try:
        with open(path) as stream:
            return stream.read(maximum).strip()
    except OSError as error:
        return {'unavailable': str(error)}


def temperature():
    rows = [p for p in Path('/sys/class/thermal').glob('thermal_zone*')
            if read(p / 'type') == 'on5xelte-g3d-tmu']
    if len(rows) != 1:
        raise ValueError('Qualified on5xelte thermal zone absent or ambiguous')
    value = int(read(rows[0] / 'temp'))
    if not 0 < value < 60000:
        raise ValueError('Temperature outside initial probe envelope (0..60 C)')
    return value


def execute(name, command, timeout=8, bionic=False):
    STATE['stage'] = name
    start = time.monotonic()
    try:
        environment = os.environ.copy()
        if bionic:
            environment['LD_LIBRARY_PATH'] = '/usr/lib:/system/lib:/vendor/lib'
        result = subprocess.run(command, capture_output=True, text=True,
                                errors='replace', timeout=timeout, env=environment)
        record = {'command': command, 'returncode': result.returncode,
                  'stdout': result.stdout[-32768:], 'stderr': result.stderr[-32768:]}
    except subprocess.TimeoutExpired as error:
        record = {'command': command, 'returncode': None, 'error': 'timeout',
                  'stdout': str(error.stdout)[-32768:], 'stderr': str(error.stderr)[-32768:]}
    record['seconds'] = time.monotonic() - start
    STATE['tests'][name] = record
    if record['returncode'] != 0:
        raise ValueError(name + ' failed; see fixed USB logs')
    return record['stdout']


def in_chroot(*args):
    return ['/bin/busybox', 'chroot', str(ROOT), '/system/bin/linker', '/usr/bin/mali32-probe', *args]


def abi_gate():
    with LOCK:
        try:
            STATE['temperatures_mc'] = []
            for _ in range(4):
                STATE['temperatures_mc'].append(temperature())
                time.sleep(.25)
            execute('insmod', ['/bin/busybox', 'insmod', '/mali_kbase.ko'])
            if not Path('/dev/mali0').exists():
                raise ValueError('Driver did not register /dev/mali0')
            execute('closure-dev', ['/bin/busybox', 'mount', '--bind', '/dev', str(ROOT / 'dev')])
            execute('closure-proc', ['/bin/busybox', 'mount', '-t', 'proc', 'proc', str(ROOT / 'proc')])
            output = execute('abi', in_chroot('--abi', '/dev/mali0'), bionic=True)
            if 'MALI32_PROPERTIES_PASS no_gpu_jobs_submitted=1' not in output:
                raise ValueError('Real T720 property gate did not pass')
            STATE['temperatures_mc'].append(temperature())
            STATE['stage'] = 'abi-passed'
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            STATE['error'] = str(error)
            STATE['stage'] = 'failed'


def render_gate():
    with LOCK:
        try:
            if STATE['stage'] != 'render-requested':
                raise ValueError('ABI gate must pass once before the bounded render probe')
            STATE['irq_before'] = read('/proc/interrupts', 65536)
            STATE['temperatures_mc'].append(temperature())
            output = execute('render', in_chroot('--render', '/system/vendor/lib/egl/libGLES_mali.so'), 10, bionic=True)
            STATE['irq_after'] = read('/proc/interrupts', 65536)
            STATE['temperatures_mc'].append(temperature())
            if 'MALI32_RENDER_PASS' not in output:
                raise ValueError('Hardware render marker absent')
            STATE['stage'] = 'render-passed'
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            STATE['error'] = str(error)
            STATE['stage'] = 'failed'


def status():
    return {**STATE, 'protocol': 1, 'mode': 'boot', 'mode_ready': True,
            'pfm_ready': False, 'modes': ['boot', 'flash', 'pfm'],
            'kernel': os.uname().release, 'boot_id': read('/proc/sys/kernel/random/boot_id'),
            'cpu_online': read('/sys/devices/system/cpu/online'),
            'storage': 'not mounted; block devices read-only; BOOT unchanged'}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, value):
        data = json.dumps(value).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == '/v1/status':
            self.reply(200, status())
        elif self.path in ['/v1/logs', '/v1/diagnostics']:
            kernel = subprocess.run(['/bin/dmesg'], capture_output=True, text=True, timeout=3)
            self.reply(200, {'state': status(), 'logs': {'kernel': kernel.stdout[-98304:],
                        'init': read('/run/validloader/init.log'),
                        'gpu_power': read('/sys/firmware/on5xelte-hwstate/gpu_power_state'),
                        'thermal': read('/sys/firmware/on5xelte-hwstate/thermal_observation'),
                        'interrupts': read('/proc/interrupts', 65536)}})
        else:
            self.reply(404, {'error': 'Unknown endpoint'})

    def do_POST(self):
        try:
            length = int(self.headers.get('Content-Length', '-1'))
            if not 0 <= length <= 256:
                raise ValueError('Request too large')
            request = json.loads(self.rfile.read(length))
            if self.path == '/v1/abi' and request == {} and STATE['stage'] == 'ready':
                STATE['stage'] = 'abi-requested'
                self.reply(200, {'accepted': True, 'test': 'module init and monitor-context properties'})
                threading.Thread(target=abi_gate, daemon=True).start()
            elif self.path == '/v1/render' and request == {} and STATE['stage'] == 'abi-passed':
                STATE['stage'] = 'render-requested'
                self.reply(200, {'accepted': True, 'test': '64x64 pbuffer plus one compute result'})
                threading.Thread(target=render_gate, daemon=True).start()
            elif self.path == '/v1/mode' and request in [{'mode': 'flash'}, {'mode': 'pfm'}]:
                self.reply(200, {**status(), 'error': '', 'reboot_to_loader': True})
                threading.Timer(1, lambda: subprocess.run(['/usr/sbin/validloader-reboot', 'normal'])).start()
            else:
                raise ValueError('Only fixed ABI/render tests and return to loader are allowed')
        except (ValueError, OSError) as error:
            self.reply(409, {'error': str(error)})


def main():
    if b'samsung,on5xelte\0' not in Path('/proc/device-tree/compatible').read_bytes():
        raise SystemExit('Wrong hardware')
    server = ThreadingHTTPServer(('172.31.57.2', 45874), Handler, bind_and_activate=False)
    server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b'vldusb0\0')
    server.server_bind()
    server.server_activate()
    STATE['stage'] = 'ready'
    server.serve_forever()


if __name__ == '__main__':
    main()
