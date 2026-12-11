#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Target OS state migration and matching boot-success acknowledgement."""
from pathlib import Path
import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
import time

BASE = Path('/.validloader-data/nura')

def fsync_dir(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def atomic(path, value):
    new = path.with_name(path.name + '.new')
    with new.open('w') as f:
        json.dump(value, f); f.flush(); os.fsync(f.fileno())
    os.replace(new, path); fsync_dir(path.parent)

def same(a, b):
    if a.is_symlink() or b.is_symlink():
        return a.is_symlink() and b.is_symlink() and os.readlink(a) == os.readlink(b)
    return a.is_file() and b.is_file() and a.read_bytes() == b.read_bytes()

def prepare(identity, defaults_root=Path('/etc'), initial_home=Path('/home'), initial_var=Path('/var/lib')):
    data = BASE / 'data'; data.mkdir(mode=0o700, parents=True, exist_ok=True)
    current = data / 'etc'; candidate = data / 'etc.new'; previous = data / 'etc.previous'
    marker = data / 'version.json'
    state = json.loads(marker.read_text()) if marker.exists() else {}
    if previous.exists() and not current.exists():
        os.replace(previous, current)
    if state.get('id') != identity:
        if candidate.exists():
            shutil.rmtree(candidate)
        # Preserve original permissions, owners and symlinks via cp -a.
        __import__('subprocess').run(['cp', '-a', str(current if current.exists() else defaults_root), str(candidate)], check=True)
        old = BASE / 'system' / state.get('id', identity) / 'etc-defaults'
        new = defaults_root
        if current.exists():
            for path in new.rglob('*'):
                relative = path.relative_to(new); dest = candidate / relative; base = old / relative
                if any(parent.is_symlink() or parent.exists() and not parent.is_dir()
                       for parent in dest.parents if parent.is_relative_to(candidate) and parent != candidate):
                    continue
                if path.is_dir() and not path.is_symlink():
                    dest.mkdir(exist_ok=True)
                elif not dest.exists() and not dest.is_symlink() or same(dest, base):
                    if dest.exists() or dest.is_symlink():
                        dest.unlink()
                    if path.is_symlink():
                        dest.symlink_to(os.readlink(path))
                    else:
                        shutil.copy2(path, dest)
            if old.exists():
                for path in old.rglob('*'):
                    relative = path.relative_to(old); dest = candidate / relative
                    if not (new / relative).exists() and not (new / relative).is_symlink() and same(dest, path):
                        dest.unlink()
        defaults = BASE / 'system' / identity / 'etc-defaults'
        if not defaults.exists():
            __import__('subprocess').run(['cp', '-a', str(defaults_root), str(defaults)], check=True)
        if previous.exists():
            shutil.rmtree(previous)
        os.sync()
        if current.exists():
            os.replace(current, previous); fsync_dir(data)
        os.replace(candidate, current); fsync_dir(data)
        atomic(marker, {'id': identity})
    if not (data / 'home').exists():
        __import__('subprocess').run(['cp', '-a', str(initial_home), str(data / 'home')], check=True)
    for name in ['flatpak', 'bluetooth', 'AccountsService']:
        if not (data / name).exists():
            if (initial_var / name).exists():
                __import__('subprocess').run(['cp', '-a', str(initial_var / name), str(data / name)], check=True)
            else:
                (data / name).mkdir(mode=0o755)
    if previous.exists():
        shutil.rmtree(previous)

def graphical_ready():
    return bool(graphical_diagnostics()['ready'])

def graphical_diagnostics():
    """Observe current Phoc shell-state, greeter and hardware-context evidence.

    Phosh D-Bus APIs are supplemental: Phrog is a separate greeter. A current
    compositor's shell-state UP event establishes that its startup shield
    was lowered; processes and Wayland sockets alone do not.
    """
    processes = {}
    for path in Path('/proc').glob('[0-9]*/comm'):
        try:
            name = path.read_text().strip()
            if name in {'phoc', 'phosh', 'phrog'}:
                processes.setdefault(name, []).append(int(path.parent.name))
        except (OSError, ValueError):
            pass

    sockets = []
    sessions = {}
    for runtime in sorted(Path('/run/user').glob('[0-9]*')):
        uid = runtime.name
        user = None
        try:
            user = pwd.getpwuid(int(uid)).pw_name
        except (KeyError, ValueError):
            pass
        wayland = []
        for path in runtime.glob('wayland-*'):
            try:
                if stat.S_ISSOCK(path.stat().st_mode):
                    wayland.append(path.name)
                    sockets.append({'uid': int(uid), 'user': user, 'name': path.name})
            except OSError:
                pass
        if user and (runtime / 'bus').is_socket():
            sessions[uid] = {'uid': int(uid), 'user': user, 'runtime': str(runtime),
                             'wayland_sockets': wayland,
                             'screen_saver': {'owner': False, 'call_ok': False, 'inactive': False},
                             'phosh_debug': {'owner': False}}
            session = sessions[uid]
            env = ['runuser', '-u', user, '--', 'env', 'XDG_RUNTIME_DIR=' + str(runtime),
                   'DBUS_SESSION_BUS_ADDRESS=unix:path=' + str(runtime / 'bus')]

            def dbus(args):
                try:
                    result = subprocess.run([*env, 'gdbus', 'call', '--session', *args],
                                            capture_output=True, text=True, timeout=3)
                    return {'ok': result.returncode == 0,
                            'response': (result.stdout + result.stderr)[-512:]}
                except (OSError, subprocess.SubprocessError) as error:
                    return {'ok': False, 'response': str(error)[:250]}

            ss_owner = dbus(['--dest', 'org.freedesktop.DBus', '--object-path', '/org/freedesktop/DBus',
                             '--method', 'org.freedesktop.DBus.NameHasOwner', 'org.gnome.ScreenSaver'])
            session['screen_saver']['owner'] = ss_owner['ok'] and '(true,)' in ss_owner['response']
            if session['screen_saver']['owner']:
                active = dbus(['--dest', 'org.gnome.ScreenSaver', '--object-path', '/org/gnome/ScreenSaver',
                               '--method', 'org.gnome.ScreenSaver.GetActive'])
                session['screen_saver']['call_ok'] = active['ok'] and ('(true,)' in active['response'] or '(false,)' in active['response'])
                session['screen_saver']['inactive'] = active['ok'] and '(false,)' in active['response']
                session['screen_saver']['response'] = active['response']

            phosh_owner = dbus(['--dest', 'org.freedesktop.DBus', '--object-path', '/org/freedesktop/DBus',
                                '--method', 'org.freedesktop.DBus.NameHasOwner',
                                'mobi.phosh.Shell.DebugControl'])
            session['phosh_debug']['owner'] = phosh_owner['ok'] and '(true,)' in phosh_owner['response']

    drm_cards = sorted(p.name for p in Path('/dev/dri').glob('card[0-9]*')) if Path('/dev/dri').exists() else []
    # A NameOwner for DebugControl is acquired at the end of Phosh's shell
    # setup, just before Phosh sends Phoc the UP state that lowers its shield.
    shell_up = any(s['phosh_debug']['owner'] and s['screen_saver']['call_ok']
                   and s['screen_saver']['inactive']
                   for s in sessions.values())
    # Phrog is a separate greeter process and need not export Phosh's D-Bus
    # APIs. Observe the exact current compositor's Wayland shell-state event.
    compositor_states = {}
    gpu_contexts = []
    for pid in processes.get('phoc', []):
        try:
            result = subprocess.run(['journalctl', '-b', '_PID=' + str(pid), '-o', 'cat',
                                     '-g', 'Shell state changed:', '-n', '1', '--no-pager'],
                                    capture_output=True, text=True, timeout=3)
            events = re.findall(r'Shell state changed: ([0-9]+)', result.stdout)
            compositor_states[str(pid)] = int(events[-1]) if events else None
            for fd in (Path('/proc') / str(pid) / 'fd').iterdir():
                target = fd.resolve()
                if target.parent != Path('/dev/dri') or not target.name.startswith('renderD'):
                    continue
                driver = Path('/sys/class/drm') / target.name / 'device/driver'
                if driver.resolve().name == 'panfrost':
                    gpu_contexts.append({'pid': pid, 'node': str(target), 'driver': 'panfrost'})
        except (OSError, subprocess.SubprocessError):
            pass
    compositor_up = any(value == 1 for value in compositor_states.values())
    ready = bool(processes.get('phoc') and (processes.get('phosh') or processes.get('phrog'))
                 and sockets and drm_cards and compositor_up)
    render_allowed = {'WLR_RENDERER', 'WLR_RENDERER_ALLOW_SOFTWARE', 'WLR_RENDER_DRM_DEVICE',
                      'WLR_DRM_DEVICES', 'LIBGL_ALWAYS_SOFTWARE', 'MESA_LOADER_DRIVER_OVERRIDE',
                      'GSK_RENDERER', 'GDK_BACKEND', 'GBM_BACKEND'}
    render_processes = []
    for name, pids in processes.items():
        for pid in pids:
            values = {}
            try:
                for item in (Path('/proc') / str(pid) / 'environ').read_bytes().split(b'\0'):
                    key, sep, value = item.partition(b'=')
                    decoded = key.decode(errors='replace')
                    if sep and decoded in render_allowed:
                        values[decoded] = value[:512].decode(errors='replace')
            except OSError:
                pass
            render_processes.append({'name': name, 'pid': pid, 'environment': values})
    return {'ready': ready, 'processes': processes, 'wayland_sockets': sockets,
            'drm_cards': drm_cards, 'sessions': sessions, 'render_processes': render_processes,
            'compositor_shell_states': compositor_states, 'panfrost_contexts': gpu_contexts,
            'phosh_dbus_ready': shell_up,
            'wall_time': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
            'kernel': os.uname().release, 'uptime': Path('/proc/uptime').read_text().strip(),
            'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()}

def cleanup_old(identity):
    keep = {identity}
    for directory in (BASE / 'staging').iterdir():
        if not re.fullmatch('[0-9a-f]{64}', directory.name) or directory.is_symlink():
            continue
        try:
            record = json.loads((directory / 'journal.json').read_text())
        except (OSError, ValueError):
            continue
        if record.get('state') != 'committed' and isinstance(record.get('base'), dict):
            keep.add(record['base'].get('id'))
        elif record.get('state') == 'committed' and directory.name != identity:
            shutil.rmtree(directory)
    for directory in (BASE / 'system').iterdir():
        if re.fullmatch('[0-9a-f]{64}', directory.name) and directory.name not in keep and not directory.is_symlink():
            shutil.rmtree(directory)
    fsync_dir(BASE / 'system'); fsync_dir(BASE / 'staging')

def success():
    args = dict(a.split('=', 1) for a in Path('/proc/cmdline').read_text().split() if '=' in a)
    identity = args.get('nura.build', '')
    if not re.fullmatch('[0-9a-f]{64}', identity):
        raise ValueError('Missing validloader build identity')
    marker = BASE / 'state/boot-attempt.json'
    pending = json.loads(marker.read_text())
    if pending != {'id': identity, 'pending': True}:
        raise ValueError('Boot attempt identity mismatch')
    deadline = time.monotonic() + 180
    while not graphical_ready():
        if time.monotonic() >= deadline:
            raise ValueError('Phosh compositor/greeter did not become ready; boot remains unconfirmed')
        time.sleep(.5)
    atomic(BASE / 'state/boot-success.json', {'id': identity, 'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()})
    marker.unlink(); fsync_dir(marker.parent)
    try:
        cleanup_old(identity)
    except OSError as error:
        print('Deferred old-system cleanup: ' + str(error), file=sys.stderr)

if __name__ == '__main__':
    if sys.argv[1:] == ['success']:
        success()
    elif len(sys.argv) == 3 and sys.argv[1] == 'prepare' and re.fullmatch('[0-9a-f]{64}', sys.argv[2]):
        prepare(sys.argv[2])
    else:
        raise SystemExit('Usage: validloader-state prepare BUILD_ID | success')
