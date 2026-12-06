#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Target OS state migration and matching boot-success acknowledgement."""
from pathlib import Path
import json
import os
import re
import shutil
import sys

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

def prepare(identity):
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
        __import__('subprocess').run(['cp', '-a', str(current if current.exists() else Path('/etc')), str(candidate)], check=True)
        old = BASE / 'system' / state.get('id', identity) / 'etc-defaults'
        new = Path('/etc')
        if current.exists():
            for path in new.rglob('*'):
                relative = path.relative_to(new); dest = candidate / relative; base = old / relative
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
            __import__('subprocess').run(['cp', '-a', '/etc', str(defaults)], check=True)
        if previous.exists():
            shutil.rmtree(previous)
        os.sync()
        if current.exists():
            os.replace(current, previous); fsync_dir(data)
        os.replace(candidate, current); fsync_dir(data)
        atomic(marker, {'id': identity})
    if not (data / 'home').exists():
        __import__('subprocess').run(['cp', '-a', '/home', str(data / 'home')], check=True)
    for name in ['flatpak', 'bluetooth', 'AccountsService']:
        (data / name).mkdir(mode=0o755, exist_ok=True)
    if previous.exists():
        shutil.rmtree(previous)

def success():
    args = dict(a.split('=', 1) for a in Path('/proc/cmdline').read_text().split() if '=' in a)
    identity = args.get('nura.build', '')
    if not re.fullmatch('[0-9a-f]{64}', identity):
        raise ValueError('Missing validloader build identity')
    marker = BASE / 'state/boot-attempt.json'
    pending = json.loads(marker.read_text())
    if pending != {'id': identity, 'pending': True}:
        raise ValueError('Boot attempt identity mismatch')
    atomic(BASE / 'state/boot-success.json', {'id': identity, 'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()})
    marker.unlink(); fsync_dir(marker.parent)

if __name__ == '__main__':
    if sys.argv[1:] == ['success']:
        success()
    elif len(sys.argv) == 3 and sys.argv[1] == 'prepare' and re.fullmatch('[0-9a-f]{64}', sys.argv[2]):
        prepare(sys.argv[2])
    else:
        raise SystemExit('Usage: validloader-state prepare BUILD_ID | success')
