#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compile every kbase object, without producing a deployable phone image."""
import argparse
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


def prepare_phone(linux, build, out):
    """Reuse proven peripheral inputs; never alter the loader BOOT image."""
    base = build / 'service'
    base.mkdir()
    repo = os.environ['GITHUB_REPOSITORY']
    service_run = '48759264279'
    meta = json.loads(subprocess.check_output(
        ['gh', 'api', f'repos/{repo}/actions/runs/{service_run}']))
    jobs = json.loads(subprocess.check_output(
        ['gh', 'api', f'repos/{repo}/actions/runs/{service_run}/jobs']))
    if (meta['path'].split('@')[0] != '.github/workflows/on5xelte-service.yml' or
            not any(j['name'] == 'service' and j['conclusion'] == 'success' for j in jobs['jobs'])):
        raise SystemExit('Pinned service prerequisite not qualified')
    run(['gh', 'run', 'download', service_run, '--repo', repo,
         '--name', 'on5xelte-service-' + meta['head_sha'], '--dir', base])
    run(['sha256sum', '--check', 'SHA256SUMS'], cwd=base)
    (out / 'service-input.json').write_text(json.dumps(meta, indent=2) + '\n')
    experiments = ROOT / 'experiments'
    for name in ['early-framebuffer', 'usb-cmu', 'buttons', 'pmic-irq-fault',
                 'binding-examples', 'touch', 'restart', 'storage']:
        patch = base / 'kernel-input' / (name + '.patch')
        directory = 'on5xelte-smp-verbose' if name == 'early-framebuffer' else 'on5xelte-usb-ssh'
        if patch.read_bytes() != (experiments / directory / (name + '.patch')).read_bytes():
            raise SystemExit('Peripheral patch differs from accepted service input: ' + name)
        run(['git', '-C', linux, 'apply', '--check', patch])
        run(['git', '-C', linux, 'apply', patch])
    e = experiments / 'on5xelte-service'
    for name in ['nura-pmic-observer.patch', 'nura-buck1-supply.patch',
                 'nura-gpu.patch', 'nura-tmu.patch']:
        run(['git', '-C', linux, 'apply', '--check', e / name])
        run(['git', '-C', linux, 'apply', e / name])
    shutil.copy2(e / 'on5xelte-hwstate.c', linux / 'drivers/soc/samsung/on5xelte-hwstate.c')
    with (linux / 'drivers/soc/samsung/Makefile').open('a') as stream:
        stream.write('\nobj-$(CONFIG_EXYNOS_SPEEDY) += on5xelte-hwstate.o\n')
    (linux / '.config').write_bytes((base / 'kernel-input/resolved.config').read_bytes())
    return base


def finish_phone(linux, driver, make, base, out, manifest):
    # Compile shared providers first, then the genuine full link and modpost.
    run([*make, '-j2', 'drivers/mfd/s2mpu06.o', 'drivers/soc/samsung/on5xelte-hwstate.o',
         'drivers/regulator/s2mpu06-buck1-firmware.o',
         'drivers/clk/samsung/clk-exynos7570-g3d.o',
         'drivers/pmdomain/samsung/exynos7570-g3d-pd.o',
         'drivers/thermal/samsung/exynos_tmu.o'])
    run([*make, '-j2', 'Image', 'modules'])
    run([*make, 'INSTALL_MOD_PATH=' + str(out / 'kernel-root'), 'modules_install'])
    for path in (out / 'kernel-root/lib/modules').glob('*/*'):
        if path.is_symlink() and path.name in ('source', 'build'):
            path.unlink()
    for name, source in [('Image', linux / 'arch/arm64/boot/Image'),
                         ('Module.symvers', linux / 'Module.symvers'),
                         ('System.map', linux / 'System.map')]:
        shutil.copy2(source, out / name)
    dtb = out / 'on5xelte.dtb'
    shutil.copy2(base / 'phone-service/on5xelte-service.dtb', dtb)
    staged = subprocess.check_output(['python3', ROOT / 'scripts/ci/on5xelte-nura-gpu-dtb.py', dtb])
    (out / 'staged-gpu.json').write_bytes(staged)
    tmu = '/thermal-sensor@10130000'
    for name, kind, values in [('compatible', 's', ['samsung,exynos7570-tmu']),
                               ('reg', 'x', ['0', '10130000', '200']),
                               ('#thermal-sensor-cells', 'x', ['0']),
                               ('status', 's', ['okay'])]:
        run(['fdtput', '-p', '-t', kind, dtb, tmu, name, *values])
    for prop in ('kaslr-seed', 'rng-seed'):
        if subprocess.run(['fdtget', dtb, '/chosen', prop], capture_output=True).returncode == 0:
            run(['fdtput', '-d', dtb, '/chosen', prop])
    release = subprocess.check_output([*map(str, make), '-s', 'kernelrelease'], text=True).strip()
    (out / 'kernel.release').write_text(release + '\n')
    ko = driver / 'mali_kbase.ko'
    if not ko.is_file():
        raise SystemExit('Real linked kbase module missing')
    manifest.update(kernel_release=release, module_sha256=hashlib.sha256(ko.read_bytes()).hexdigest(),
                    image_sha256=hashlib.sha256((out / 'Image').read_bytes()).hexdigest(),
                    result='PASS full Image and module modpost/link; boot/runtime NOT RUN')
    # Exact generated hashes; no raw stock files, no private calibration inputs.
    paths = sorted(p for p in out.rglob('*') if p.is_file() and p.name not in ('SHA256SUMS', 'result.json'))
    (out / 'SHA256SUMS').write_text(''.join(
        hashlib.sha256(p.read_bytes()).hexdigest() + '  ' + str(p.relative_to(out)) + '\n' for p in paths))


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('Kernel compilation runs only in GitHub Actions')
    parser = argparse.ArgumentParser()
    parser.add_argument('--phone-kernel', action='store_true')
    args = parser.parse_args()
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
        base = prepare_phone(linux, build, out) if args.phone_kernel else None
        driver = linux / 'drivers/gpu/arm/midgard'
        shutil.copytree(source / 'driver/product/kernel/drivers/gpu/arm/midgard', driver)
        # Register real Kconfig choices before resolution; do not inject unknown
        # CONFIG_ values on the compiler command line.
        with (linux / 'drivers/gpu/Kconfig').open('a') as stream:
            stream.write('\nsource "drivers/gpu/arm/midgard/Kconfig"\n')
        with (linux / 'drivers/gpu/Makefile').open('a') as stream:
            stream.write('\nobj-$(CONFIG_MALI_MIDGARD) += arm/midgard/\n')
        make = ['make', '-C', linux, 'ARCH=arm64', 'CROSS_COMPILE=aarch64-linux-gnu-']
        if not args.phone_kernel:
            run([*make, 'defconfig'])
        else:
            run(['bash', linux / 'scripts/kconfig/merge_config.sh', '-m', '.config',
                 ROOT / 'experiments/on5xelte-service/nura.config.fragment'], cwd=linux)
        config = ROOT / 'experiments/on5xelte-service/kbase/config.fragment'
        run(['bash', linux / 'scripts/kconfig/merge_config.sh', '-m', '.config', config], cwd=linux)
        run([*make, 'olddefconfig'])
        resolved = (linux / '.config').read_text()
        (out / 'kernel.config').write_text(resolved)
        for setting in ['CONFIG_MALI_MIDGARD=m', 'CONFIG_COMPAT=y',
                        'CONFIG_ARM64_4K_PAGES=y', 'CONFIG_SYNC_FILE=y',
                        'CONFIG_MALI_DMA_FENCE=y', '# CONFIG_DRM_PANFROST is not set']:
            if setting not in resolved.splitlines():
                raise SystemExit('Unresolved required configuration: ' + setting)
        # Kconfig omits symbols hidden below an unselected expert menu. Their
        # definitions exist in the pinned Kconfig; absence resolves to n.
        for symbol in ('MALI_NO_MALI', 'MALI_DEVFREQ', 'MALI_MIDGARD_DVFS'):
            if any('CONFIG_' + symbol + '=' + v in resolved for v in ('y', 'm')):
                raise SystemExit('Mock GPU or unqualified DVFS enabled: ' + symbol)
        if args.phone_kernel:
            for setting in ['CONFIG_EXYNOS_SPEEDY=y', 'CONFIG_EXYNOS_PM_DOMAINS=y',
                            'CONFIG_REGULATOR_S2MPU06_FIRMWARE=y', 'CONFIG_EXYNOS_THERMAL=y',
                            'CONFIG_NR_CPUS=4']:
                if setting not in resolved.splitlines():
                    raise SystemExit('Missing phone prerequisite: ' + setting)
        run([*make, '-j2', 'modules_prepare'])
        # Link only the relocatable driver object. No modpost without a genuine
        # kernel Module.symvers; no fake empty symbol/version files.
        run([*make, '-k', '-j2', 'M=' + str(driver), 'mali_kbase.o'])
        # KUTF is selected by the driver's debug configuration but is a sibling
        # module, so linking mali_kbase.o alone does not compile its sources.
        if any('CONFIG_MALI_KUTF=' + value in resolved.splitlines() for value in ('y', 'm')):
            run([*make, '-j2', 'M=' + str(driver), 'tests/kutf/kutf_suite.o'])
        obj = driver / 'mali_kbase.o'
        run(['aarch64-linux-gnu-readelf', '-h', obj])
        (out / 'undefined-symbols.txt').write_text(subprocess.check_output(
            ['aarch64-linux-gnu-nm', '-u', obj], text=True))
        manifest['object_sha256'] = hashlib.sha256(obj.read_bytes()).hexdigest()
        manifest['object_bytes'] = obj.stat().st_size
        manifest['result'] = 'PASS all kbase objects; module link/runtime outstanding'
        if args.phone_kernel:
            finish_phone(linux, driver, make, base, out, manifest)
    except BaseException as exc:
        manifest['result'] = 'FAIL'
        manifest['error'] = str(exc)
        raise
    finally:
        result.write_text(json.dumps(manifest, indent=2) + '\n')


if __name__ == '__main__':
    main()
