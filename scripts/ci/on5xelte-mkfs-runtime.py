#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Qualify the hash-pinned ARM64 ext4 formatter on disposable files in Actions."""
from pathlib import Path
import hashlib
import json
import os
import struct
import subprocess
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[2]

def main():
    assert os.environ.get('GITHUB_ACTIONS') == 'true', 'Target execution belongs to Actions'
    out = ROOT / 'dist/flash-tools/mkfs'; out.mkdir(parents=True)
    stage = out / 'root'; stage.mkdir()
    lockfile = ROOT / 'experiments/on5xelte-service/mkfs-runtime-lock.json'
    lock = json.loads(lockfile.read_text())
    for row in lock['packages']:
        data = urllib.request.urlopen(row['url'], timeout=60).read()
        assert len(data) == row['bytes'] and hashlib.sha256(data).hexdigest() == row['sha256']
        archive = out / row['file']; archive.write_bytes(data)
        with tarfile.open(archive) as tar:
            for item in tar.getmembers():
                if item.name.startswith('.'):
                    continue
                target = stage / item.name
                assert target.resolve().is_relative_to(stage.resolve())
                if item.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif item.isreg():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(tar.extractfile(item).read()); target.chmod(item.mode)
                elif item.issym():
                    assert not item.linkname.startswith('/') and (target.parent / item.linkname).resolve().is_relative_to(stage.resolve())
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.unlink(missing_ok=True); target.symlink_to(item.linkname)
        archive.unlink()
    fmt = lock['formatter']
    for path, expected in [(fmt['formatter_path'], fmt['formatter_sha256']),
                           (fmt['formatter_config'], fmt['formatter_config_sha256'])]:
        assert hashlib.sha256((stage / path).read_bytes()).hexdigest() == expected
    env = {**os.environ, 'MKE2FS_CONFIG': str(stage / fmt['formatter_config'])}
    command = ['qemu-aarch64', '-cpu', 'cortex-a53', str(stage / 'lib/ld-musl-aarch64.so.1'),
               '--library-path', str(stage / 'usr/lib') + ':' + str(stage / 'lib')]
    def execute(args):
        result = subprocess.run([*command, *map(str, args)], env=env, check=True, capture_output=True, text=True)
        return result.stdout + result.stderr
    version = execute([stage / fmt['formatter_path'], '-V'])
    assert '1.47.4' in version
    image = out / 'fixture.ext4'
    try:
        with image.open('wb') as f:
            f.truncate(64 << 20)
        formatted = execute([stage / fmt['formatter_path'], '-t', 'ext4', '-F', '-b', '4096', '-I', '256', '-m', '0',
                             '-L', 'NURA_TEST', '-E', 'nodiscard,lazy_itable_init=0,lazy_journal_init=0', image])
        with image.open('rb') as f:
            f.seek(1024); sb = f.read(1024)
        assert sb[56:58] == b'\x53\xef' and sb[120:136].rstrip(b'\0') == b'NURA_TEST'
        assert struct.unpack_from('<I', sb, 4)[0] * (1024 << struct.unpack_from('<I', sb, 24)[0]) == 64 << 20
        checked = execute([stage / 'sbin/e2fsck', '-fn', image])
    finally:
        image.unlink(missing_ok=True)
    (out / 'execution.txt').write_text(version + formatted + checked)
    files = {str(p.relative_to(stage)): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in stage.rglob('*') if p.is_file()}
    archive = out / 'root.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        tar.add(stage, arcname='root')
    (out / 'result.json').write_text(json.dumps({'result': 'PASS', 'CPU': 'Cortex-A53',
        'lock_sha256': hashlib.sha256(lockfile.read_bytes()).hexdigest(), 'files': files,
        'archive_sha256': hashlib.sha256(archive.read_bytes()).hexdigest(),
        'checks': ['target version', 'target 64 MiB ext4 format', 'superblock geometry and label', 'target read-only e2fsck'],
        'phone_actions': []}, indent=2) + '\n')

if __name__ == '__main__':
    main()
