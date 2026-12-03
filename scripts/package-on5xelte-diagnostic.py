#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Privately repack a verified legacy ON5XELTE BOOT; never upload its inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import tarfile


def digest(parts):
    value = hashlib.sha1()
    for part in parts:
        value.update(part)
        value.update(struct.pack('<I', len(part)))
    return value.digest()


def unpack(data):
    if data[:8] != b'ANDROID!' or len(data) < 2048:
        raise ValueError('Not a legacy Android boot image')
    words = struct.unpack_from('<10I', data, 8)
    if words[7] != 2048 or words[1] != 0x10008000 or words[3] != 0x11000000:
        raise ValueError('Unexpected ON5XELTE boot layout')
    if words[4] != 0:
        raise ValueError('Unexpected second-stage payload')
    page = words[7]
    offset = page
    parts = []
    for index in (0, 2, 4, 8):
        size = words[index]
        if offset + size > len(data):
            raise ValueError('Truncated component')
        parts.append(data[offset:offset + size])
        offset += (size + page - 1) // page * page
    if parts[3][:4] != b'DTBH':
        raise ValueError('Missing Samsung DTBH table')
    if digest(parts) != data[576:596]:
        raise ValueError('Reference legacy header SHA-1 does not verify')
    if not data[offset:].startswith(b'SEANDROIDENFORCE'):
        raise ValueError('Missing expected Samsung footer')
    return data[:page], parts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--reference-sha256', required=True)
    parser.add_argument('--loader', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    source = args.reference.read_bytes()
    if hashlib.sha256(source).hexdigest() != args.reference_sha256:
        raise ValueError('Reference SHA-256 mismatch')
    header, parts = unpack(source)
    loader = args.loader.read_bytes()
    if len(loader) < 64 or len(loader) > 0x100000 or loader[56:60] != b'ARM\x64':
        raise ValueError('Expected a small ARM64 diagnostic Image')
    if struct.unpack_from('<Q', loader, 8)[0] != 0x80000:
        raise ValueError('Diagnostic Image offset differs from stock ARM64 Image')
    if b'DIAGNOSTIC READY - validloader is running' not in loader:
        raise ValueError('Not the standalone diagnostic loader')
    if b'samsung-on5xelte' not in loader:
        raise ValueError('Wrong target')
    parts[0] = loader
    header = bytearray(header)
    struct.pack_into('<I', header, 8, len(loader))
    header[576:608] = digest(parts) + b'\0' * 12
    result = bytes(header)
    for part in parts:
        result += part + b'\0' * (-len(part) % 2048)
    # Known bootable custom TWRP uses this 16-byte footer. Do not retain a
    # stock cryptographic signature after replacing the signed kernel.
    result += b'SEANDROIDENFORCE'
    if len(result) >= 33554432 - 4096:
        raise ValueError('BOOT partition margin exhausted')
    new_header, new_parts = unpack(result)
    if new_parts[1:] != parts[1:] or new_parts[0] != loader:
        raise ValueError('Repack changed retained stock components')
    if new_header[12:576] != bytes(header)[12:576]:
        raise ValueError('Unexpected header modification')
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    image = out / 'boot.img'
    if image.exists() or (out / 'on5xelte-uniloader-diagnostic.tar').exists():
        raise ValueError('Output exists; use a new directory')
    image.write_bytes(result)
    with tarfile.open(out / 'on5xelte-uniloader-diagnostic.tar', 'w', format=tarfile.USTAR_FORMAT) as tar:
        tar.add(image, arcname='boot.img')
    with tarfile.open(out / 'on5xelte-uniloader-diagnostic.tar') as tar:
        if tar.getnames() != ['boot.img'] or tar.extractfile('boot.img').read() != result:
            raise ValueError('TAR verification failed')
    report = {
        'target': 'SM-G570F/on5xelte', 'purpose': 'diagnostic splash only; no Linux',
        'hardware_boot_tested': False, 'reference_sha256': args.reference_sha256,
        'loader_sha256': hashlib.sha256(loader).hexdigest(),
        'retained_components': ['stock ramdisk', 'stock DTBH'],
        'stock_signature_retained': False, 'footer': 'SEANDROIDENFORCE (custom TWRP convention)',
        'partition': 'BOOT only; never RECOVERY, PIT, EFS or userdata',
        'local_private_packaging': True,
    }
    (out / 'package-manifest.json').write_text(json.dumps(report, indent=2) + '\n')
    files = sorted(p for p in out.iterdir() if p.is_file() and p.name != 'SHA256SUMS')
    (out / 'SHA256SUMS').write_text(''.join(
        f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n' for p in files))
    print('Verified legacy header, unchanged ramdisk/DTBH, partition size and TAR contents.')
    print('Prepared diagnostic boot.img and single-partition Odin TAR. No flash performed.')


if __name__ == '__main__':
    main()
