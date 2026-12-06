#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Pinned static ARMv8.0 legacy kexec-tools build (Actions only)."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
REVISION = '12469cc6e39de77bb31e1dadfbd10c5d0282d45b'
SHA256 = 'd981d0e524a47e1abc38c4405c05f6d96ed2120e486a983890a982c80ef042d2'

def main():
    assert os.environ.get('GITHUB_ACTIONS') == 'true', 'Target execution belongs to Actions'
    out = ROOT / 'dist/flash-tools'; out.mkdir(parents=True)
    build = ROOT / 'artifacts/kexec-tools'; build.mkdir(parents=True)
    data = urllib.request.urlopen('https://codeload.github.com/horms/kexec-tools/tar.gz/' + REVISION, timeout=60).read()
    assert hashlib.sha256(data).hexdigest() == SHA256
    archive = build / 'source.tar.gz'; archive.write_bytes(data)
    with tarfile.open(archive) as tar:
        tar.extractall(build, filter='data')
    source = build / ('kexec-tools-' + REVISION)
    env = {**os.environ, 'CC': 'aarch64-linux-gnu-gcc', 'BUILD_CC': 'gcc',
           'CFLAGS': '-Os -march=armv8-a -mbranch-protection=none', 'LDFLAGS': '-static'}
    for command in [['./bootstrap'], ['./configure', '--build=x86_64-pc-linux-gnu',
                    '--host=aarch64-linux-gnu', '--target=aarch64-linux-gnu', '--without-zlib',
                    '--without-lzma', '--without-zstd', '--without-xen'], ['make', '-j2']]:
        subprocess.run(command, cwd=source, env=env, check=True)
    target = out / 'kexec'
    subprocess.run(['aarch64-linux-gnu-strip', '-o', target, source / 'build/sbin/kexec'], check=True)
    subprocess.run(['qemu-aarch64', '-cpu', 'cortex-a53', target, '--version'], check=True)
    proof = {'source': REVISION, 'archive_sha256': SHA256, 'binary_sha256': hashlib.sha256(target.read_bytes()).hexdigest(),
             'static': True, 'armv8_0_cortex_a53': 'version executed', 'legacy_DTB_handoff': 'requires system QEMU and hardware qualification'}
    (out / 'provenance.json').write_text(json.dumps(proof, indent=2) + '\n')

if __name__ == '__main__':
    main()
