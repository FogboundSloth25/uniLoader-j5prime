#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build an isolated Bionic worker; no proprietary or device inputs in CI."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {
    'epoxy': ('https://github.com/anholt/libepoxy.git',
              'c84bc9459357a40e46e2fec0408d04fbdde2c973'),
    'virgl': ('https://gitlab.freedesktop.org/virgl/virglrenderer.git',
              '48bea0935e1aa258b8045825b87d9948fc9f39dd'),
}


def run(args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('All render worker builds belong to GitHub Actions')
    parser = argparse.ArgumentParser()
    parser.add_argument('--ndk', type=Path, required=True)
    args = parser.parse_args()
    if 'Pkg.Revision = 27.2.12479018' not in (args.ndk / 'source.properties').read_text():
        raise SystemExit('Unexpected NDK')
    build = ROOT / 'artifacts/mali32-worker'
    out = ROOT / 'dist/mali32/worker'
    build.mkdir(parents=True)
    out.mkdir(parents=True)
    stage = build / 'stage'
    stage.mkdir()
    bins = args.ndk / 'toolchains/llvm/prebuilt/linux-x86_64/bin'
    cross = build / 'android-arm32.ini'
    cross.write_text(f'''[binaries]
c = '{bins}/armv7a-linux-androideabi26-clang'
cpp = '{bins}/armv7a-linux-androideabi26-clang++'
ar = '{bins}/llvm-ar'
strip = '{bins}/llvm-strip'
pkg-config = 'pkg-config'
[host_machine]
system = 'android'
cpu_family = 'arm'
cpu = 'armv7a'
endian = 'little'
[properties]
needs_exe_wrapper = true
[built-in options]
c_link_args = ['-Wl,-z,relro,-z,now']
''')
    env = {**os.environ, 'PKG_CONFIG_LIBDIR': str(stage / 'usr/lib/pkgconfig'),
           'PKG_CONFIG_SYSROOT_DIR': str(stage)}
    for name, (url, revision) in SOURCES.items():
        source = build / name
        run(['git', 'init', source])
        run(['git', '-C', source, 'remote', 'add', 'origin', url])
        run(['git', '-C', source, 'fetch', '--depth=1', 'origin', revision])
        run(['git', '-C', source, 'checkout', '--detach', 'FETCH_HEAD'])
        assert subprocess.check_output(['git', '-C', source, 'rev-parse', 'HEAD'], text=True).strip() == revision
        options = ['--prefix=/usr', '--libdir=lib', '--buildtype=release', '--cross-file', cross]
        if name == 'epoxy':
            options += ['-Dglx=no', '-Degl=yes', '-Dx11=false', '-Dtests=false', '-Ddocs=false']
        else:
            # The existing no-GBM EGL implementation accepts a native default
            # display. Enable that implementation for Android as for the other
            # non-GBM platforms, without pretending a DRM/GBM provider exists.
            meson = source / 'meson.build'
            text = meson.read_text()
            before = '      if with_host_windows or with_host_darwin\n         have_egl = true'
            if text.count(before) != 1:
                raise SystemExit('Pinned EGL configuration context changed')
            meson.write_text(text.replace(before, '      if with_host_windows or with_host_darwin or with_host_android\n         have_egl = true'))
            (out / 'android-default-display.patch').write_text(subprocess.check_output(
                ['git', '-C', source, 'diff'], text=True))
            options += ['-Dplatforms=egl', '-Dvenus=false', '-Dvideo=false', '-Dtests=false',
                        '-Ddrm-renderers=[]', '-Dtracing=none']
        output = build / (name + '-build')
        run(['meson', 'setup', output, source, *options], env=env)
        run(['meson', 'compile', '-C', output, '-j', '2'], env=env)
        run(['meson', 'install', '-C', output, '--destdir', stage], env=env)
    install = out / 'rootfs'
    install.mkdir()
    # Keep the full open-source runtime closure and symlinks; no device blob.
    import shutil
    shutil.copytree(stage / 'usr/bin', install / 'usr/bin')
    shutil.copytree(stage / 'usr/lib', install / 'usr/lib', symlinks=True)
    files = {}
    for path in install.rglob('*'):
        if not path.is_file() or path.is_symlink():
            continue
        data = path.read_bytes()
        if data[:4] != b'\x7fELF':
            continue
        if data[4] != 1 or int.from_bytes(data[18:20], 'little') != 40:
            raise SystemExit('Non-ARM32 ELF in worker output')
        elf = subprocess.check_output([bins / 'llvm-readelf', '-d', path], text=True)
        files[str(path.relative_to(install))] = {
            'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data),
            'dynamic': elf}
    if 'usr/bin/virgl_test_server' not in files:
        raise SystemExit('ARM32 worker missing')
    (out / 'build.json').write_text(json.dumps({
        'git_revision': os.environ.get('GITHUB_SHA'), 'ndk': '27.2.12479018',
        'sources': SOURCES, 'files': files,
        'runtime': 'NOT RUN: stock Bionic/Mali and compatible kbase are private hardware prerequisites',
        'publication': 'Open-source worker only; no stock blobs'}, indent=2) + '\n')


if __name__ == '__main__':
    main()
