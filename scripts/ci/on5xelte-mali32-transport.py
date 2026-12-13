#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actions-only ARM64 GLES -> ARM32 vtest, explicitly software host rendering."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
INPUTS = {
    'armv7': '0bfc1d72e51e9549422457c6af82d9372bf9eb843da3750a81b74af71b05cc8f',
    'aarch64': 'd5b86450b26f7c28fd3a9384615e5b7054d1fb16addcabd8444478598dfb7672',
}


def run(args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def client_runtime(root, out):
    """Package only the tested aarch64 encoder and its musl/Mesa dependencies."""
    pending = ['probe', 'lib/ld-musl-aarch64.so.1', 'usr/lib/libEGL.so.1',
               'usr/lib/libGLESv2.so.2', 'usr/lib/dri/swrast_dri.so']
    files = {}
    while pending:
        name = pending.pop()
        if name in files:
            continue
        path = root / name
        if path.is_symlink():
            link = os.readlink(path)
            target = os.path.normpath(os.path.join('/', os.path.dirname(name), link)).lstrip('/')
            files[name] = {'link': link}
            pending.append(target)
            continue
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise RuntimeError('Missing client runtime file ' + name)
        files[name] = {'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        dynamic = subprocess.check_output(['readelf', '-d', path], text=True)
        for dep in re.findall(r'\(NEEDED\).*?\[(.*?)\]', dynamic):
            choices = ['lib/' + dep, 'usr/lib/' + dep]
            pending.append(next(p for p in choices if os.path.lexists(root / p)))
    archive = out / 'client64.tar.gz'
    with tarfile.open(archive, 'w:gz', compresslevel=8) as stream:
        for name in sorted(files):
            stream.add(root / name, arcname=name, recursive=False)
    return {'sha256': hashlib.sha256(archive.read_bytes()).hexdigest(), 'files': files}


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true' or os.geteuid() != 0:
        raise SystemExit('QEMU/chroot fixture runs only in GitHub Actions as root')
    out = ROOT / 'dist/mali32-transport'
    out.mkdir(parents=True, exist_ok=True)
    build = ROOT / 'artifacts/mali32-transport'
    build.mkdir(parents=True, exist_ok=True)
    shared = build / 'shared'
    shared.mkdir()
    mounted = []
    worker = None
    result = {'revision': os.environ.get('GITHUB_SHA'), 'result': 'FAIL',
              'hardware_test': False,
              'substitutions': ['QEMU user emulation for both ARM architectures',
                                'ARM32 Mesa llvmpipe instead of stock Mali/kbase'],
              'acceptance': 'ARM64 virpipe ES3.1 pixel and compute results through ARM32 worker',
              'rootfs_sha256': INPUTS}
    try:
        roots = {}
        for arch, digest in INPUTS.items():
            root = build / arch
            root.mkdir()
            archive = build / (arch + '.tar.gz')
            url = f'https://dl-cdn.alpinelinux.org/alpine/v3.25/releases/{arch}/alpine-minirootfs-3.25.0-{arch}.tar.gz'
            data = urllib.request.urlopen(url, timeout=60).read()
            if hashlib.sha256(data).hexdigest() != digest:
                raise RuntimeError('Rootfs checksum mismatch: ' + arch)
            archive.write_bytes(data)
            with tarfile.open(archive) as stream:
                stream.extractall(root, filter='fully_trusted')
            shutil.copy2('/etc/resolv.conf', root / 'etc/resolv.conf')
            (root / 'etc/apk/repositories').write_text(
                'https://dl-cdn.alpinelinux.org/alpine/v3.25/main\n'
                'https://dl-cdn.alpinelinux.org/alpine/v3.25/community\n')
            for source, target in [('/proc', 'proc'), ('/dev', 'dev'), (shared, 'tmp')]:
                run(['mount', '--bind', source, root / target])
                mounted.append(root / target)
            packages = ['mesa-egl', 'mesa-gles', 'mesa-dri-gallium']
            packages += ['virglrenderer'] if arch == 'armv7' else ['build-base', 'mesa-dev']
            run(['chroot', root, '/sbin/apk', 'add', '--no-cache', *packages])
            (out / (arch + '-packages.txt')).write_bytes(
                subprocess.check_output(['chroot', root, '/sbin/apk', 'info', '-v']))
            roots[arch] = root
        source = roots['aarch64'] / 'probe.c'
        shutil.copy2(ROOT / 'experiments/on5xelte-service/mali32-probe.c', source)
        run(['chroot', roots['aarch64'], '/usr/bin/cc', '-O2', '-Wall', '-Wextra', '-Werror',
             '-DVTEST_TRANSPORT_PROBE', '/probe.c', '-ldl', '-o', '/probe'])
        # Independently verify the executable identities, not just the rootfs names.
        for name, path, elf_class, machine in [
                ('worker', roots['armv7'] / 'usr/bin/virgl_test_server', 1, 40),
                ('client', roots['aarch64'] / 'probe', 2, 183)]:
            data = path.read_bytes()
            if data[:5] != b'\x7fELF' + bytes([elf_class]) or int.from_bytes(data[18:20], 'little') != machine:
                raise RuntimeError('Wrong binary architecture: ' + name)
            result[name] = {'elf_class': elf_class, 'machine': machine,
                            'sha256': hashlib.sha256(data).hexdigest()}
        with (out / 'worker.log').open('w') as log:
            worker = subprocess.Popen(['chroot', str(roots['armv7']), '/usr/bin/env',
                'LIBGL_ALWAYS_SOFTWARE=1', 'GALLIUM_DRIVER=llvmpipe', 'EGL_PLATFORM=surfaceless',
                '/usr/bin/virgl_test_server', '--use-egl-surfaceless', '--use-gles', '--no-fork'],
                stdout=log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline and not (shared / '.virgl_test').is_socket():
                if worker.poll() is not None:
                    raise RuntimeError('ARM32 worker exited before socket creation')
                time.sleep(.2)
            if not (shared / '.virgl_test').is_socket():
                raise RuntimeError('ARM32 worker socket timeout')
            client = subprocess.run(['chroot', str(roots['aarch64']), '/usr/bin/env',
                'LIBGL_ALWAYS_SOFTWARE=1', 'GALLIUM_DRIVER=virpipe', 'EGL_PLATFORM=surfaceless',
                '/probe', '--render', '/usr/lib/libEGL.so.1'],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=180)
            (out / 'client.log').write_text(client.stdout)
            result['client_returncode'] = client.returncode
            if client.returncode != 0 or not all(marker in client.stdout for marker in [
                    'pointer_bits=64', 'GL_RENDERER=virgl', 'MALI32_PIXELS_PASS',
                    'MALI32_COMPUTE_PASS', 'MALI32_RENDER_PASS']):
                raise RuntimeError('Mixed-architecture GLES31 correctness failed')
            result['client_runtime'] = client_runtime(roots['aarch64'], out)
            result['result'] = 'PASS'
    finally:
        if worker is not None:
            worker.terminate()
            try:
                worker.wait(timeout=10)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=10)
        for mount in reversed(mounted):
            run(['umount', mount])
        (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
