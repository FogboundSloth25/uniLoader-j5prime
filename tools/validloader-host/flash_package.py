#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Strict signed Flash ZIP v1. Same implementation runs on host and device."""
import hashlib
import os
from pathlib import Path
import re
import struct
import zipfile
from pfm_protocol import ProtocolError, canonical, decode_json, ed25519_sign, ed25519_verify

DOMAIN = b'VALIDLOADER-FLASH-MANIFEST-v1\0'
CHUNK = 4 * 1024 * 1024
MAX_MANIFEST = 1024 * 1024
COMPONENTS = {'kernel': ('kernel/Image', 64 << 20),
              'initramfs': ('kernel/initramfs', 128 << 20),
              'dtb': ('kernel/on5xelte.dtb', 2 << 20),
              'rootfs': ('rootfs/rootfs.img', 12 << 30),
              'loader': ('loader/boot.img', 32 << 20)}

def digest(data):
    return hashlib.sha256(data).hexdigest()

def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ProtocolError('Integer outside allowed range')
    return value

def valid_hash(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise ProtocolError('Invalid SHA256')
    return value

def validate_manifest(raw, signature, public_key, bypass=False):
    if len(raw) > MAX_MANIFEST:
        raise ProtocolError('Manifest too large')
    m = decode_json(raw, maximum=MAX_MANIFEST)
    if not isinstance(m, dict) or canonical(m) != raw:
        raise ProtocolError('Manifest must use canonical JSON')
    if not bypass:
        ed25519_verify(DOMAIN + raw, signature, public_key)
    elif len(signature) != 64:
        raise ProtocolError('Invalid signature length')
    if set(m) != {'format', 'board', 'arch', 'channel', 'build', 'state_schema', 'components', 'provenance'}:
        raise ProtocolError('Unknown or missing manifest field')
    integer(m['format'], 1, 1)
    integer(m['state_schema'], 1, 1)
    if (m['format'], m['board'], m['arch'], m['channel'], m['state_schema']) != (1, 'samsung,on5xelte', 'aarch64', 'edge', 1):
        raise ProtocolError('Unsupported format, board, architecture, channel or state schema')
    if not isinstance(m['build'], str) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,79}', m['build']):
        raise ProtocolError('Invalid build identifier')
    if not isinstance(m['provenance'], dict) or len(canonical(m['provenance'])) > 65536:
        raise ProtocolError('Invalid provenance')
    components = m['components']
    if not isinstance(components, dict) or not {'kernel', 'initramfs', 'dtb', 'rootfs'} <= set(components) <= set(COMPONENTS):
        raise ProtocolError('Invalid component set')
    for name, entry in components.items():
        path, maximum = COMPONENTS[name]
        if not isinstance(entry, dict) or set(entry) != {'path', 'size', 'sha256', 'chunks'} or entry['path'] != path:
            raise ProtocolError('Invalid component declaration')
        size = integer(entry['size'], 1, maximum)
        valid_hash(entry['sha256'])
        if not isinstance(entry['chunks'], list) or len(entry['chunks']) != (size + CHUNK - 1) // CHUNK:
            raise ProtocolError('Invalid chunk map')
        for h in entry['chunks']:
            valid_hash(h)
    return m

def inspect_header(name, data):
    if name == 'kernel' and (len(data) < 64 or data[56:60] != b'ARM\x64'):
        raise ProtocolError('Kernel is not an AArch64 Image')
    if name == 'dtb' and (len(data) < 40 or data[:4] != b'\xd0\x0d\xfe\xed' or struct.unpack('>I', data[4:8])[0] > len(data)):
        raise ProtocolError('Invalid DTB header')
    if name == 'rootfs' and (len(data) < 2048 or data[1080:1082] != b'\x53\xef'):
        raise ProtocolError('Rootfs is not an ext4 image')
    if name == 'loader' and data[:8] != b'ANDROID!':
        raise ProtocolError('Loader is not an Android boot image')

class Package:
    def __init__(self, path, public_key, bypass=False):
        self.zip = zipfile.ZipFile(path)
        try:
            names = self.zip.namelist()
            if len(names) != len(set(names)) or not 6 <= len(names) <= 7:
                raise ProtocolError('Duplicate, missing or extra ZIP entries')
            for e in self.zip.infolist():
                if e.orig_filename != e.filename or '\x00' in e.orig_filename:
                    raise ProtocolError('Ambiguous ZIP filename')
                if e.flag_bits & 1 or e.is_dir() or e.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise ProtocolError('Unsupported ZIP entry')
                mode = e.external_attr >> 16
                if mode & 0o170000 not in (0, 0o100000):
                    raise ProtocolError('ZIP links and special files are forbidden')
            if self.zip.getinfo('manifest.json').file_size > MAX_MANIFEST or self.zip.getinfo('manifest.sig').file_size != 64:
                raise ProtocolError('Manifest or signature size')
            self.raw = self.zip.read('manifest.json')
            self.signature = self.zip.read('manifest.sig')
            self.manifest = validate_manifest(self.raw, self.signature, public_key, bypass)
            self.id = digest(self.raw)
            expected = {'manifest.json', 'manifest.sig'} | {e['path'] for e in self.manifest['components'].values()}
            if set(names) != expected:
                raise ProtocolError('ZIP inventory differs from signed manifest')
            for e in self.manifest['components'].values():
                if self.zip.getinfo(e['path']).file_size != e['size']:
                    raise ProtocolError('ZIP size differs from signed manifest')
        except BaseException:
            self.zip.close()
            raise

    def chunks(self, name, start=0):
        e = self.manifest['components'][name]
        with self.zip.open(e['path']) as f:
            for index, expected in enumerate(e['chunks']):
                data = f.read(min(CHUNK, e['size'] - index * CHUNK))
                if digest(data) != expected:
                    raise ProtocolError('Corrupt payload chunk: ' + name)
                if index == 0:
                    inspect_header(name, data if name != 'dtb' else data[:e['size']])
                if index >= start:
                    yield index, data
            if f.read(1):
                raise ProtocolError('Payload exceeds declared size')

    def verify(self):
        for name, e in self.manifest['components'].items():
            h = hashlib.sha256()
            for _, data in self.chunks(name):
                h.update(data)
            if h.hexdigest() != e['sha256']:
                raise ProtocolError('Payload digest mismatch')

    def close(self):
        self.zip.close()

def build(output, build_id, inputs, signing_key, provenance):
    manifest = {'format': 1, 'board': 'samsung,on5xelte', 'arch': 'aarch64',
                'channel': 'edge', 'build': build_id, 'state_schema': 1,
                'components': {}, 'provenance': provenance}
    for name, path in inputs.items():
        size = Path(path).stat().st_size
        integer(size, 1, COMPONENTS[name][1])
        chunks, total = [], hashlib.sha256()
        with open(path, 'rb') as f:
            while data := f.read(CHUNK):
                if not chunks:
                    inspect_header(name, data)
                chunks.append(digest(data)); total.update(data)
        manifest['components'][name] = {'path': COMPONENTS[name][0], 'size': size,
                                        'sha256': total.hexdigest(), 'chunks': chunks}
    raw = canonical(manifest)
    signature = ed25519_sign(DOMAIN + raw, signing_key)
    # Validate schema independently of signer before producing an archive.
    validate_manifest(raw, signature, None, bypass=True)
    output = Path(output)
    temp = output.with_name(output.name + '.partial')
    try:
        with zipfile.ZipFile(temp, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
            for name, data in [('manifest.json', raw), ('manifest.sig', signature)]:
                i = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)); i.external_attr = 0o100644 << 16
                z.writestr(i, data)
            for name, path in inputs.items():
                i = zipfile.ZipInfo(COMPONENTS[name][0], (2026, 1, 1, 0, 0, 0))
                i.external_attr = 0o100644 << 16; i.compress_type = zipfile.ZIP_DEFLATED
                with open(path, 'rb') as source, z.open(i, 'w', force_zip64=True) as dest:
                    while data := source.read(CHUNK):
                        dest.write(data)
        os.replace(temp, output)
    finally:
        temp.unlink(missing_ok=True)
    return digest(raw)
