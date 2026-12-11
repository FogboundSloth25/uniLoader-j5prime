#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""USB-only OS status and return-to-loader control. No shell or storage API."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import pwd
import runpy
import socket
import stat
import subprocess
import threading

reboot_pending = False

def read_text(path, limit=4096):
    try:
        with Path(path).open() as stream:
            return stream.read(limit).strip()
    except OSError as error:
        return {'unavailable': error.strerror}

def diagnostics():
    """Fixed read-only observations; never accept paths or commands from USB."""
    cpus = {}
    for policy in sorted(Path('/sys/devices/system/cpu/cpufreq').glob('policy[0-9]*')):
        cpus[policy.name] = {name: read_text(policy / name) for name in [
            'affected_cpus', 'scaling_driver', 'scaling_governor',
            'cpuinfo_min_freq', 'cpuinfo_max_freq', 'scaling_cur_freq',
            'scaling_min_freq', 'scaling_max_freq', 'scaling_available_frequencies']}
    thermal = {}
    for zone in sorted(Path('/sys/class/thermal').glob('thermal_zone[0-9]*')):
        thermal[zone.name] = {name: read_text(zone / name) for name in ['type', 'temp', 'policy']}
    drm = {}
    for node in sorted(Path('/sys/class/drm').glob('*')):
        if not node.name.startswith(('card', 'renderD')):
            continue
        driver = node / 'device/driver'
        drm[node.name] = {'driver': driver.resolve().name if driver.exists() else None,
                          'status': read_text(node / 'status'), 'modes': read_text(node / 'modes')}
    processes = []
    # Only rendering switches are relevant; do not export whole environments.
    allowed = {'WLR_RENDERER', 'WLR_RENDERER_ALLOW_SOFTWARE', 'WLR_RENDER_DRM_DEVICE',
               'WLR_DRM_DEVICES', 'LIBGL_ALWAYS_SOFTWARE', 'MESA_LOADER_DRIVER_OVERRIDE',
               'GSK_RENDERER', 'GDK_BACKEND', 'GBM_BACKEND'}
    for proc in Path('/proc').glob('[0-9]*'):
        name = read_text(proc / 'comm')
        if name not in ['phoc', 'phosh', 'phrog', 'phosh-tour']:
            continue
        try:
            env = {}
            for entry in (proc / 'environ').read_bytes().split(b'\0'):
                key, sep, value = entry.partition(b'=')
                if sep and key.decode(errors='replace') in allowed:
                    env[key.decode()] = value[:1024].decode(errors='replace')
            processes.append({'name': name, 'pid': int(proc.name), 'render_environment': env})
        except OSError:
            pass
    return {'boot_id': read_text('/proc/sys/kernel/random/boot_id'),
            'kernel': os.uname().release, 'uptime': read_text('/proc/uptime'),
            'cpu_policies': cpus, 'thermal_zones': thermal, 'drm': drm,
            'render_processes': processes, 'memory': read_text('/proc/meminfo'),
            'hardware_observation': {name: read_text('/sys/firmware/on5xelte-hwstate/' + name)
                                     for name in ['cpu_clock_state', 'gpu_power_state', 'thermal_observation']},
            'buck1_observation': {path.parent.name: read_text(path)
                                  for path in Path('/sys/bus/platform/devices').glob('*/buck1_observation')},
            'render_journal': output(['journalctl', '-b', '_COMM=phoc', '_COMM=phrog',
                                      '_COMM=phosh', '_COMM=phosh-tour', '-n', '200', '--no-pager']),
            'fastfetch_installed': Path('/usr/bin/fastfetch').is_file(),
            'fastfetch_version': output(['/usr/bin/fastfetch', '--version'])
                                if Path('/usr/bin/fastfetch').is_file() else None,
            'shell_readiness': {user: shell_readiness(user) for user in ['greetd', 'user']},
            'renderer_evidence': output(['journalctl', '-b', '-t', 'phrog', '-t', 'phoc',
                                          '-g', 'GL renderer|GL vendor|EGL vendor|Panfrost|panfrost|llvmpipe|softpipe',
                                          '-n', '60', '--no-pager'], limit=8192),
            'graphical_session': graphical_session()}

def graphical_session():
    """Return bounded Phosh startup evidence without exposing a shell API."""
    try:
        state = runpy.run_path('/usr/libexec/validloader-state')
        return {'available': True, **state['graphical_diagnostics']()}
    except (OSError, ImportError, AttributeError, ValueError, TypeError) as error:
        return {'available': False, 'reason': str(error)[:250]}

def shell_readiness(user):
    """Observe fixed shell interfaces as their owner, without a remote command API."""
    try:
        uid = pwd.getpwnam(user).pw_uid
        runtime = Path('/run/user') / str(uid)
        if not (runtime / 'bus').is_socket():
            return {'available': False, 'reason': 'Session bus absent'}
        command = ['runuser', '-u', user, '--', 'env', 'XDG_RUNTIME_DIR=' + str(runtime),
                   'DBUS_SESSION_BUS_ADDRESS=unix:path=' + str(runtime / 'bus'),
                   'gdbus', 'call', '--session', '--dest', 'org.gnome.ScreenSaver',
                   '--object-path', '/org/gnome/ScreenSaver', '--method', 'org.gnome.ScreenSaver.GetActive']
        result = subprocess.run(command, capture_output=True, text=True, timeout=3)
        return {'available': result.returncode == 0, 'returncode': result.returncode,
                'response': (result.stdout + result.stderr)[-2048:]}
    except (KeyError, OSError, subprocess.SubprocessError) as error:
        return {'available': False, 'reason': str(error)[:250]}

def output(command, limit=65536):
    p = subprocess.run(command, capture_output=True, text=True, timeout=10)
    return (p.stdout + p.stderr)[-limit:]

def status():
    graphics = graphical_session()
    ready = bool(graphics.get('ready'))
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
            elif self.path == '/v1/diagnostics':
                self.reply(200, diagnostics())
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
