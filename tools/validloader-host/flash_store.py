# SPDX-License-Identifier: GPL-2.0-only
"""Durable, resumable filesystem installer. Never issues raw block writes."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import time
from flash_package import CHUNK, ProtocolError, digest, inspect_header, validate_manifest

def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def atomic_json(path, value):
    path = Path(path)
    tmp = path.with_name(path.name + '.new')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(value, f, sort_keys=True); f.write('\n'); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path); sync_dir(path.parent)

def read_json(path, default=None):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return default
    with os.fdopen(fd) as f:
        return json.load(f)

def health_guard():
    dev = Path('/sys/class/block/mmcblk0/device')
    life = (dev / 'life_time').read_text().lower().split()
    pre = (dev / 'pre_eol_info').read_text().strip().lower()
    if len(life) != 2 or any(x not in [f'0x{n:02x}' for n in range(1, 11)] for x in life) or pre != '0x01':
        raise ProtocolError('eMMC health blocks automatic writes; existing recorded wear policy is required')

class Store:
    def __init__(self, root, public_key, guard=health_guard):
        self.root = Path(root)
        self.public_key = public_key
        self.guard = guard
        self.lock = None

    def acquire(self):
        self.guard()
        if self.root.is_symlink():
            raise ProtocolError('Storage root is a symlink')
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.root / '.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(fd); raise ProtocolError('Storage is busy')
        self.lock = fd
        for name in ['staging', 'system', 'state', 'data']:
            p = self.root / name
            if p.is_symlink():
                raise ProtocolError('Unsafe storage directory')
            p.mkdir(mode=0o700, exist_ok=True)

    def release(self):
        if self.lock is not None:
            os.close(self.lock); self.lock = None

    def active(self):
        value = read_json(self.root / 'state/active.json')
        if value is not None and (not isinstance(value, dict) or set(value) != {'id', 'build'}):
            raise ProtocolError('Invalid active state')
        return value

    def begin(self, raw, signature, kernel_only=False, bypass=False, restart_committed=False):
        if self.lock is None:
            raise ProtocolError('Storage lock required')
        m = validate_manifest(raw, signature, self.public_key, bypass)
        identity = digest(raw)
        active = self.active()
        if kernel_only and not active:
            raise ProtocolError('Kernel-only update needs an installed system')
        names = ['kernel', 'initramfs', 'dtb'] + ([] if kernel_only else ['rootfs'])
        # BOOT is deliberately excluded: its optional component goes through PFM.
        directory = self.root / 'staging' / identity
        if directory.is_symlink():
            raise ProtocolError('Unsafe staging directory')
        directory.mkdir(mode=0o700, exist_ok=True)
        record = read_json(directory / 'journal.json')
        if record:
            if record['id'] != identity:
                raise ProtocolError('Resume identity differs')
            if record['state'] == 'committed' and not restart_committed:
                if active != {'id': identity, 'build': record['build']} or record['kernel_only'] != kernel_only:
                    raise ProtocolError('Completed transaction differs; use flash for a new installation')
                return record
            if record['state'] != 'committed':
                published = record['state'] == 'verified' and active == {'id': identity, 'build': record['build']}
                if record['kernel_only'] != kernel_only or record['base'] != active and not published:
                    raise ProtocolError('Resume identity or installed base changed')
                if record['state'] == 'preparing':
                    self.prepare_files(directory, record)
                return self.status(identity)
        required = sum(m['components'][n]['size'] for n in names) + (64 << 20)
        if shutil.disk_usage(self.root).free < required:
            raise ProtocolError('Not enough free space for staged update: need ' + str(required) + ' bytes')
        for name, data in [('manifest.json', raw), ('manifest.sig', signature)]:
            fd = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'wb') as f:
                f.write(data); f.flush(); os.fsync(f.fileno())
        record = {'id': identity, 'build': m['build'], 'state': 'preparing',
                  'kernel_only': kernel_only, 'base': active, 'names': names,
                  'chunks': {n: 0 for n in names}, 'bypassed': bool(bypass)}
        atomic_json(directory / 'journal.json', record)
        self.prepare_files(directory, record)
        return self.status(identity)

    def prepare_files(self, directory, record):
        # A committed rootfs can have changed legitimately while Nura was running.
        # Break old staging hardlinks before accepting bytes for a fresh reinstall.
        # The durable preparing state makes interruption here safe to repeat.
        for name in ['kernel', 'initramfs', 'dtb', 'rootfs']:
            (directory / (name + '.bin')).unlink(missing_ok=True)
        sync_dir(directory)
        record['state'] = 'receiving'
        atomic_json(directory / 'journal.json', record)

    def directory(self, identity):
        from flash_package import valid_hash
        valid_hash(identity)
        p = self.root / 'staging' / identity
        if p.is_symlink():
            raise ProtocolError('Unsafe transaction directory')
        return p

    def status(self, identity):
        p = self.directory(identity)
        r = read_json(p / 'journal.json')
        if not r:
            raise ProtocolError('Transaction not found')
        return r

    def chunk(self, identity, name, index, data):
        if self.lock is None:
            raise ProtocolError('Storage lock required')
        p = self.directory(identity); r = self.status(identity)
        if r['state'] != 'receiving' or name not in r['names'] or type(index) is not int:
            raise ProtocolError('Unexpected upload')
        m = json.loads((p / 'manifest.json').read_bytes())
        e = m['components'][name]
        if not 0 <= index < len(e['chunks']):
            raise ProtocolError('Chunk index outside component')
        expected_size = min(CHUNK, e['size'] - index * CHUNK)
        if len(data) != expected_size or digest(data) != e['chunks'][index]:
            raise ProtocolError('Chunk digest or length mismatch')
        if index > r['chunks'][name]:
            raise ProtocolError('Chunks must be uploaded in order')
        if index == 0:
            inspect_header(name, data)
        fd = os.open(p / (name + '.bin'), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ProtocolError('Staging target is not regular')
            if index < r['chunks'][name]:
                if os.pread(fd, expected_size, index * CHUNK) != data:
                    raise ProtocolError('Previously acknowledged chunk changed')
                return r
            offset = 0
            while offset < len(data):
                n = os.pwrite(fd, data[offset:], index * CHUNK + offset)
                if n <= 0:
                    raise ProtocolError('Short filesystem write')
                offset += n
            os.fsync(fd)
            if digest(os.pread(fd, len(data), index * CHUNK)) != e['chunks'][index]:
                raise ProtocolError('Independent chunk readback mismatch')
        finally:
            os.close(fd)
        r['chunks'][name] += 1
        atomic_json(p / 'journal.json', r)
        return r

    def commit(self, identity):
        if self.lock is None:
            raise ProtocolError('Storage lock required')
        p = self.directory(identity)
        r = self.status(identity)
        if r['state'] == 'committed':
            if self.active() != {'id': identity, 'build': r['build']}:
                raise ProtocolError('Completed transaction is no longer active')
            return r
        m = json.loads((p / 'manifest.json').read_bytes())
        for name in r['names']:
            e = m['components'][name]
            if r['chunks'][name] != len(e['chunks']):
                raise ProtocolError('Upload incomplete')
            fd = os.open(p / (name + '.bin'), os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as f:
                h = hashlib.sha256()
                while data := f.read(CHUNK):
                    h.update(data)
                if f.tell() != e['size'] or h.hexdigest() != e['sha256']:
                    raise ProtocolError('Final readback mismatch')
        if self.active() not in [r['base'], {'id': identity, 'build': r['build']}]:
            raise ProtocolError('Installed base changed during update')
        r['state'] = 'verified'; atomic_json(p / 'journal.json', r)
        destination = self.root / 'system' / identity
        destination.mkdir(mode=0o700, exist_ok=True)
        for name in r['names']:
            # Hard links retain durable staging evidence for crash/retry recovery.
            target = destination / (name + '.bin')
            temp = destination / (name + '.new')
            temp.unlink(missing_ok=True)
            os.link(p / (name + '.bin'), temp, follow_symlinks=False)
            os.replace(temp, target)
        if r['kernel_only']:
            source = self.root / 'system' / r['base']['id'] / 'rootfs.bin'
            if not (destination / 'rootfs.bin').exists():
                os.link(source, destination / 'rootfs.bin', follow_symlinks=False)
        for name in ['manifest.json', 'manifest.sig']:
            if not (destination / name).exists():
                os.link(p / name, destination / name, follow_symlinks=False)
        atomic_json(destination / 'installed.json', {'manifest': identity, 'signature_bypassed': r['bypassed'],
                    'kernel_only': r['kernel_only'], 'rootfs_base': r['base'] if r['kernel_only'] else None})
        sync_dir(destination)
        atomic_json(self.root / 'state/active.json', {'id': identity, 'build': m['build']})
        for name in ['boot-attempt.json', 'boot-once.json']:
            (self.root / 'state' / name).unlink(missing_ok=True)
        sync_dir(self.root / 'state')
        r['state'] = 'committed'; atomic_json(p / 'journal.json', r)
        return r

    def factory_reset(self):
        if self.lock is None or not self.active():
            raise ProtocolError('Installed system and storage lock required')
        tomb = self.root / 'data.reset'
        if tomb.is_symlink() or (self.root / 'data').is_symlink():
            raise ProtocolError('Unsafe data directory')
        # An interrupted reset resumes deletion of the tomb, never follows links.
        if not tomb.exists():
            os.rename(self.root / 'data', tomb); sync_dir(self.root)
        (self.root / 'data').mkdir(mode=0o700, exist_ok=True); sync_dir(self.root)
        shutil.rmtree(tomb)
        for name in ['boot-attempt.json', 'boot-once.json']:
            (self.root / 'state' / name).unlink(missing_ok=True)
        sync_dir(self.root / 'state')
        return {'factory_reset': True, 'system_preserved': True}
