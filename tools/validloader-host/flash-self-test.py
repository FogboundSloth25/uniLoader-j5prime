#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Real signatures, ZIP input validation and crash/resume tests on ordinary files."""
from pathlib import Path
import hashlib
import json
import os
import struct
import subprocess
import tempfile
import zipfile
from flash_package import CHUNK, Package, ProtocolError, build, validate_manifest, canonical
from flash_store import Store, atomic_json
from pfm_protocol import decode_json, ed25519_sign
from flash_package import DOMAIN, MAX_MANIFEST

def rejects(fn):
    try:
        fn()
    except (ValueError, OSError, zipfile.BadZipFile, KeyError):
        return
    raise AssertionError('Required rejection did not occur')

def main():
    checks = []
    with tempfile.TemporaryDirectory(prefix='validloader-flash-test-') as temporary:
        root = Path(temporary); key = root / 'key'; pub = root / 'pub'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(key)], check=True, capture_output=True)
        subprocess.run(['openssl', 'pkey', '-in', str(key), '-pubout', '-out', str(pub)], check=True, capture_output=True)
        inputs = {n: root / n for n in ['kernel', 'initramfs', 'dtb', 'rootfs']}
        inputs['kernel'].write_bytes(bytes(56) + b'ARM\x64' + bytes(4))
        inputs['initramfs'].write_bytes(b'initramfs test fixture, not a target boot image')
        inputs['dtb'].write_bytes(b'\xd0\x0d\xfe\xed' + struct.pack('>I', 40) + bytes(32))
        data = bytearray(os.urandom(CHUNK * 2 + 4096)); data[1080:1082] = b'\x53\xef'
        inputs['rootfs'].write_bytes(data)
        archive = root / 'test.zip'
        build(archive, 'fixture-1', inputs, key, {'fixture': 'native regular-file IO, no kernel boot'})
        package = Package(archive, pub); package.verify(); checks.append('actual Ed25519 and complete ZIP payload verification')
        large = json.loads(package.raw)
        large['components']['rootfs']['size'] = 12 << 30
        large['components']['rootfs']['chunks'] = ['a' * 64] * ((12 << 30) // CHUNK)
        large_raw = canonical(large)
        assert 65536 < len(large_raw) < MAX_MANIFEST
        large_sig = ed25519_sign(DOMAIN + large_raw, key)
        assert validate_manifest(large_raw, large_sig, pub) == large
        rejects(lambda: decode_json(large_raw))
        rejects(lambda: validate_manifest(b' ' * (MAX_MANIFEST + 1), bytes(64), None, bypass=True))
        rejects(lambda: decode_json(b'{"padding":"' + b'a' * 70000 + b'","x":1,"x":2}', maximum=MAX_MANIFEST))
        checks.append('12 GiB Flash chunk map accepted with signature and bounded strict JSON; PFM 64 KiB limit retained')
        rejects(lambda: validate_manifest(package.raw + b' ', package.signature, pub))
        rejects(lambda: validate_manifest(package.raw, bytes(64), pub)); checks.append('tampered signature and noncanonical manifest rejected')
        malformed = json.loads(package.raw); malformed['format'] = True
        rejects(lambda: validate_manifest(canonical(malformed), bytes(64), None, bypass=True))
        checks.append('JSON Boolean cannot impersonate an integer format version')
        with zipfile.ZipFile(root / 'duplicate.zip', 'w') as z:
            for i in range(6):
                z.writestr('manifest.json', b'{}')
        rejects(lambda: Package(root / 'duplicate.zip', pub)); checks.append('duplicate ZIP entries rejected')
        store = Store(root / 'userdata/nura', pub, guard=lambda: None); store.acquire()
        receipt = store.begin(package.raw, package.signature)
        rejects(lambda: store.chunk(package.id, 'rootfs', 1, bytes(CHUNK)))
        rejects(lambda: store.chunk(package.id, 'rootfs', 0, bytes(CHUNK)))
        rejects(lambda: store.commit(package.id)); checks.append('out-of-order, corrupt chunks and incomplete commit rejected')
        for name in receipt['names']:
            for index, chunk in package.chunks(name):
                store.chunk(package.id, name, index, chunk)
                if name == 'rootfs' and index == 0:
                    store.release()
                    store = Store(root / 'userdata/nura', pub, guard=lambda: None); store.acquire()
                    resumed = store.begin(package.raw, package.signature)
                    assert resumed['chunks']['rootfs'] == 1
                    store.chunk(package.id, name, index, chunk)
        checks.append('durable reconnect/resume and idempotent acknowledged-chunk replay')
        done = store.commit(package.id); assert done['state'] == 'committed'
        assert store.active()['id'] == package.id
        checks.append('full independent readback precedes active-state publication')
        assert store.commit(package.id)['state'] == 'committed'
        journal = store.status(package.id); journal['state'] = 'verified'
        atomic_json(store.directory(package.id) / 'journal.json', journal)
        assert store.begin(package.raw, package.signature)['state'] == 'verified'
        assert store.commit(package.id)['state'] == 'committed'
        checks.append('commit/reply-loss and post-publication crash recovery')
        active_root = store.root / 'system' / package.id / 'rootfs.bin'
        changed = bytes([data[0] ^ 1])
        with active_root.open('r+b') as f:
            f.write(changed); f.flush(); os.fsync(f.fileno())
        result = store.begin(package.raw, package.signature, restart_committed=True)
        assert all(v == 0 for v in result['chunks'].values())
        result['state'] = 'preparing'
        atomic_json(store.directory(package.id) / 'journal.json', result)
        store.release(); store = Store(root / 'userdata/nura', pub, guard=lambda: None); store.acquire()
        result = store.begin(package.raw, package.signature)
        assert result['state'] == 'receiving' and all(v == 0 for v in result['chunks'].values())
        checks.append('interrupted reinstall preparation resumes without changing active files')
        for name in result['names']:
            for index, chunk in package.chunks(name):
                store.chunk(package.id, name, index, chunk)
        with active_root.open('rb') as f:
            assert f.read(1) == changed
        atomic_json(store.root / 'state/boot-attempt.json', {'id': package.id, 'pending': True})
        atomic_json(store.root / 'state/boot-once.json', {'id': package.id})
        store.commit(package.id)
        assert active_root.read_bytes() == data
        assert not (store.root / 'state/boot-attempt.json').exists()
        assert not (store.root / 'state/boot-once.json').exists()
        checks.append('same-package reinstall replaces changed rootfs only after verification and clears stale boot state')
        data_path = store.root / 'data/home/user'; data_path.mkdir(parents=True)
        (data_path / 'keep').write_text('user data')
        inputs['kernel'].write_bytes(inputs['kernel'].read_bytes() + b'new kernel fixture')
        build(root / 'new.zip', 'fixture-2', inputs, key, {})
        second = Package(root / 'new.zip', pub)
        result = store.begin(second.raw, second.signature, kernel_only=True)
        for name in result['names']:
            for index, chunk in second.chunks(name):
                store.chunk(second.id, name, index, chunk)
        store.commit(second.id)
        assert (data_path / 'keep').read_text() == 'user data'
        assert (store.root / 'system' / second.id / 'rootfs.bin').read_bytes() == data
        checks.append('kernel-only update retains rootfs and persistent home')
        assert not (store.root / 'system' / second.id / 'loader.bin').exists()
        store.factory_reset(); assert store.active()['id'] == second.id
        assert not (store.root / 'data/home').exists()
        assert (store.root / 'system' / second.id / 'rootfs.bin').exists()
        checks.append('factory reset preserves installed system and removes data')
        store.release(); second.close(); package.close()
        def blocked():
            raise ProtocolError('fixture health refusal')
        denied = Store(root / 'blocked', pub, guard=blocked)
        rejects(denied.acquire); assert not (root / 'blocked').exists()
        checks.append('health guard runs before filesystem mutation')
    print(json.dumps({'result': 'PASS', 'checks': checks, 'hardware': 'not tested', 'QEMU': 'not run'}, indent=2))

if __name__ == '__main__':
    main()
