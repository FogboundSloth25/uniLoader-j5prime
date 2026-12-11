#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compile every kbase object, without producing a deployable phone image."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
LINUX = 'fe6ff8d5d675c01793b9f051d16055dd4aa75244'
KBASE = '2c2accf67356463ee661627b8705429256011dcb'


def run(args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def checkout(path, url, revision):
    run(['git', 'init', path])
    run(['git', '-C', path, 'remote', 'add', 'origin', url])
    run(['git', '-C', path, 'fetch', '--depth=1', 'origin', revision])
    run(['git', '-C', path, 'checkout', '--detach', 'FETCH_HEAD'])
    actual = subprocess.check_output(['git', '-C', path, 'rev-parse', 'HEAD'], text=True).strip()
    if actual != revision:
        raise SystemExit('Source revision mismatch')


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('Kernel compilation runs only in GitHub Actions')
    out = ROOT / 'dist/kbase'
    build = ROOT / 'artifacts/kbase'
    out.mkdir(parents=True)
    build.mkdir(parents=True)
    linux, source = build / 'linux', build / 'midgard'
    manifest = {'linux': LINUX, 'kbase': KBASE,
                'source_commit': os.environ.get('GITHUB_SHA'),
                'hardware': 'NOT RUN', 'deployable': False, 'result': 'IN_PROGRESS'}
    result = out / 'result.json'
    try:
        checkout(linux, 'https://github.com/torvalds/linux.git', LINUX)
        checkout(source, 'https://github.com/LibreELEC/mali-midgard.git', KBASE)
        mm_patch = ROOT / 'experiments/on5xelte-service/kbase/mm-export.patch'
        manifest['mm_export_sha256'] = hashlib.sha256(mm_patch.read_bytes()).hexdigest()
        run(['git', '-C', linux, 'apply', '--check', mm_patch])
        run(['git', '-C', linux, 'apply', mm_patch])
        patch = ROOT / 'experiments/on5xelte-service/kbase/linux74.patch'
        manifest['patch_sha256'] = hashlib.sha256(patch.read_bytes()).hexdigest()
        run(['git', '-C', source, 'apply', '--check', '--whitespace=error-all', patch])
        run(['git', '-C', source, 'apply', patch])
        driver = linux / 'drivers/gpu/arm/midgard'
        shutil.copytree(source / 'driver/product/kernel/drivers/gpu/arm/midgard', driver)
        # Register real Kconfig choices before resolution; do not inject unknown
        # CONFIG_ values on the compiler command line.
        with (linux / 'drivers/gpu/Kconfig').open('a') as stream:
            stream.write('\nsource "drivers/gpu/arm/midgard/Kconfig"\n')
        make = ['make', '-C', linux, 'ARCH=arm64', 'CROSS_COMPILE=aarch64-linux-gnu-']
        run([*make, 'defconfig'])
        config = ROOT / 'experiments/on5xelte-service/kbase/config.fragment'
        run(['bash', linux / 'scripts/kconfig/merge_config.sh', '-m', '.config', config], cwd=linux)
        run([*make, 'olddefconfig'])
        resolved = (linux / '.config').read_text()
        (out / 'kernel.config').write_text(resolved)
        for setting in ['CONFIG_MALI_MIDGARD=m', 'CONFIG_COMPAT=y',
                        'CONFIG_ARM64_4K_PAGES=y', 'CONFIG_SYNC_FILE=y',
                        'CONFIG_MALI_DMA_FENCE=y', '# CONFIG_DRM_PANFROST is not set',
                        '# CONFIG_MALI_DEVFREQ is not set']:
            if setting not in resolved.splitlines():
                raise SystemExit('Unresolved required configuration: ' + setting)
        # Kconfig omits symbols hidden below an unselected expert menu. Their
        # definitions exist in the pinned Kconfig; absence resolves to n.
        if any('CONFIG_MALI_NO_MALI=' + v in resolved for v in ('y', 'm')):
            raise SystemExit('Mock GPU must never be enabled')
        run([*make, '-j2', 'modules_prepare'])
        # Link only the relocatable driver object. No modpost without a genuine
        # kernel Module.symvers; no fake empty symbol/version files.
        run([*make, '-k', '-j2', 'M=' + str(driver), 'mali_kbase.o'])
        obj = driver / 'mali_kbase.o'
        run(['aarch64-linux-gnu-readelf', '-h', obj])
        (out / 'undefined-symbols.txt').write_text(subprocess.check_output(
            ['aarch64-linux-gnu-nm', '-u', obj], text=True))
        manifest['object_sha256'] = hashlib.sha256(obj.read_bytes()).hexdigest()
        manifest['object_bytes'] = obj.stat().st_size
        manifest['result'] = 'PASS all kbase objects; module link/runtime outstanding'
    except BaseException as exc:
        manifest['result'] = 'FAIL'
        manifest['error'] = str(exc)
        raise
    finally:
        result.write_text(json.dumps(manifest, indent=2) + '\n')


if __name__ == '__main__':
    main()
