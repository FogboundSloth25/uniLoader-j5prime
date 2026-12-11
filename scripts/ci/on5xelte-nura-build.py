#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actions-only Nura edge Image/rootfs builder; signs nothing and touches no phone."""
from pathlib import Path
import argparse
import gzip
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import tarfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[2]
E = ROOT / 'experiments/on5xelte-service'

def run(args, **kw):
    return subprocess.run(list(map(str, args)), check=True, **kw)

def git_checkout(url, path, revision):
    run(['git', 'init', path]); run(['git', '-C', path, 'remote', 'add', 'origin', url])
    run(['git', '-C', path, 'fetch', '--depth=1', 'origin', revision])
    run(['git', '-C', path, 'checkout', '--detach', 'FETCH_HEAD'])
    return subprocess.check_output(['git', '-C', path, 'rev-parse', 'HEAD'], text=True).strip()

def reuse_kernel(build, out, repo):
    cachefile = E / 'nura-kernel-cache.json'
    if not cachefile.exists():
        return False
    cache = json.loads(cachefile.read_text())
    assert cache['linux'] == 'fe6ff8d5d675c01793b9f051d16055dd4aa75244'
    run(['git', 'fetch', '--depth=1', 'origin', cache['source_commit']])
    inputs = ['experiments/on5xelte-service/config.fragment', 'experiments/on5xelte-service/nura.config.fragment',
              'experiments/on5xelte-service/on5xelte-hwstate.c',
              'experiments/on5xelte-service/nura-pmic-observer.patch',
              'experiments/on5xelte-service/nura-buck1-supply.patch',
              'experiments/on5xelte-service/nura-gpu.patch',
              'experiments/on5xelte-service/nura-tmu.patch',
              'scripts/ci/on5xelte-nura-build.py',
              'experiments/on5xelte-smp-verbose/early-framebuffer.patch',
              *['experiments/on5xelte-usb-ssh/' + n + '.patch' for n in
                ['usb-cmu', 'buttons', 'pmic-irq-fault', 'binding-examples', 'touch', 'restart', 'storage']]]
    if subprocess.run(['git', 'diff', '--quiet', cache['source_commit'], 'HEAD', '--', *inputs]).returncode:
        print('Nura kernel inputs changed; compiling fresh', flush=True)
        return False
    endpoint = f"repos/{repo}/actions/artifacts/{cache['artifact_id']}"
    meta = json.loads(subprocess.check_output(['gh', 'api', endpoint]))
    if meta['expired']:
        return False
    assert meta['digest'] == cache['artifact_digest'] and meta['size_in_bytes'] == cache['artifact_bytes']
    assert meta['workflow_run']['head_sha'] == cache['source_commit'] and meta['workflow_run']['id'] == cache['run']
    archive = build / 'compiled-nura-kernel.zip'
    with archive.open('wb') as stream:
        run(['gh', 'api', endpoint + '/zip'], stdout=stream)
    assert archive.stat().st_size == cache['artifact_bytes']
    assert 'sha256:' + hashlib.sha256(archive.read_bytes()).hexdigest() == cache['artifact_digest']
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        for name, expected in cache['files'].items():
            target = out / name
            assert target.resolve().is_relative_to(out.resolve())
            data = z.read(name)
            assert hashlib.sha256(data).hexdigest() == expected
            target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes(data)
    (out / 'inherited-kernel.json').write_text(json.dumps(cache, indent=2) + '\n')
    print('Reused pinned compiled Nura Image; handoff/DTB/userspace tests will run again', flush=True)
    return True

def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('Linux Image builds, rootfs builds and QEMU run only in GitHub Actions')
    p = argparse.ArgumentParser(); p.add_argument('--service-run', required=True); a = p.parse_args()
    os.chdir(ROOT)
    build = ROOT / 'artifacts/nura'; out = ROOT / 'dist/nura'; base = build / 'service'
    out.mkdir(parents=True); base.mkdir(parents=True)
    repo = os.environ['GITHUB_REPOSITORY']
    metadata = json.loads(subprocess.check_output(['gh', 'api', f'repos/{repo}/actions/runs/{a.service_run}']))
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    if metadata['conclusion'] != 'success':
        jobs = json.loads(subprocess.check_output(['gh', 'api', f'repos/{repo}/actions/runs/{a.service_run}/jobs']))
        qualified = any(j['name'] == 'service' and j['conclusion'] == 'success' for j in jobs['jobs'])
        if metadata.get('path', '').split('@')[0] != '.github/workflows/on5xelte-service.yml' or not qualified:
            raise SystemExit('Service prerequisite must be successful')
    service_head = metadata['head_sha']
    run(['git', 'fetch', '--depth=1', 'origin', service_head])
    run(['git', 'diff', '--exit-code', service_head, head, '--', 'experiments/on5xelte-service/config.fragment',
         'experiments/on5xelte-smp-verbose', 'experiments/on5xelte-usb-ssh'])
    run(['gh', 'run', 'download', a.service_run, '--repo', repo, '--name', 'on5xelte-service-' + service_head, '--dir', base])
    run(['sha256sum', '--check', 'SHA256SUMS'], cwd=base)
    revision = 'fe6ff8d5d675c01793b9f051d16055dd4aa75244'
    if not reuse_kernel(build, out, repo):
        linux = build / 'linux'
        revision = git_checkout('https://github.com/torvalds/linux.git', linux, 'fe6ff8d5d675c01793b9f051d16055dd4aa75244')
        for patch in ['early-framebuffer', 'usb-cmu', 'buttons', 'pmic-irq-fault', 'binding-examples', 'touch', 'restart', 'storage']:
            run(['git', '-C', linux, 'apply', '--check', base / 'kernel-input' / (patch + '.patch')])
            run(['git', '-C', linux, 'apply', base / 'kernel-input' / (patch + '.patch')])
        observer_patch = E / 'nura-pmic-observer.patch'
        run(['git', '-C', linux, 'apply', '--check', '--whitespace=error-all', observer_patch])
        run(['git', '-C', linux, 'apply', observer_patch])
        for name in ['nura-buck1-supply.patch', 'nura-gpu.patch', 'nura-tmu.patch']:
            run(['git', '-C', linux, 'apply', '--check', '--whitespace=error-all', E / name])
            run(['git', '-C', linux, 'apply', E / name])
        shutil.copy2(E / 'on5xelte-hwstate.c', linux / 'drivers/soc/samsung/on5xelte-hwstate.c')
        with (linux / 'drivers/soc/samsung/Makefile').open('a') as stream:
            stream.write('\nobj-$(CONFIG_EXYNOS_SPEEDY) += on5xelte-hwstate.o\n')
        (linux / '.config').write_bytes((base / 'kernel-input/resolved.config').read_bytes() + b'\n' + (E / 'nura.config.fragment').read_bytes())
        make = ['make', '-C', linux, 'ARCH=arm64', 'CROSS_COMPILE=aarch64-linux-gnu-']
        run([*make, 'olddefconfig'])
        config = (linux / '.config').read_text()
        for symbol in ['ARM64_4K_PAGES', 'COMPAT', 'SYSVIPC', 'CGROUPS', 'NAMESPACES', 'SECCOMP', 'BLK_DEV_LOOP', 'DRM_SIMPLEDRM', 'EXT4_FS', 'INOTIFY_USER', 'AUTOFS_FS']:
            if 'CONFIG_' + symbol + '=y' not in config:
                raise SystemExit('Required Nura kernel option did not resolve: ' + symbol)
        if any(line not in config for line in ['CONFIG_DRM_PANFROST=m', 'CONFIG_EXYNOS_SPEEDY=y',
                                               'CONFIG_THERMAL=y', 'CONFIG_THERMAL_OF=y', 'CONFIG_EXYNOS_THERMAL=y',
                                               'CONFIG_REGULATOR_S2MPU06_FIRMWARE=y', 'CONFIG_EXYNOS_PM_DOMAINS=y']):
            raise SystemExit('Panfrost module or built-in hardware observer config did not resolve')
        # Fail in the touched units before paying for the full kernel link.
        run([*make, '-j2', 'drivers/mfd/s2mpu06.o', 'drivers/soc/samsung/on5xelte-hwstate.o',
             'drivers/regulator/s2mpu06-buck1-firmware.o', 'drivers/clk/samsung/clk-exynos7570-g3d.o',
             'drivers/pmdomain/samsung/exynos7570-g3d-pd.o', 'drivers/thermal/samsung/exynos_tmu.o'])
        run([*make, '-j2', 'Image', 'modules'])
        run([*make, 'INSTALL_MOD_PATH=' + str(out / 'kernel-root'), 'modules_install'])
        for link in (out / 'kernel-root/lib/modules').glob('*/*'):
            if link.name in ['build', 'source'] and link.is_symlink():
                link.unlink()
        shutil.copy2(linux / 'arch/arm64/boot/Image', out / 'Image')
        shutil.copy2(linux / '.config', out / 'kernel.config')
        shutil.copy2(base / 'phone-service/on5xelte-service.dtb', out / 'on5xelte.dtb')
        release = subprocess.check_output([*map(str, make), '-s', 'kernelrelease'], text=True).strip()
        (out / 'kernel.release').write_text(release + '\n')
    release = (out / 'kernel.release').read_text().strip()
    shutil.copy2(base / 'phone-service/on5xelte-service.dtb', out / 'on5xelte.dtb')
    staged_gpu = subprocess.check_output(['python3', ROOT / 'scripts/ci/on5xelte-nura-gpu-dtb.py', out / 'on5xelte.dtb'])
    (out / 'staged-gpu.json').write_bytes(staged_gpu)
    # One shared TEM1455X block, not the two overlapping vendor aliases.
    tmu = '/thermal-sensor@10130000'
    run(['fdtput', '-p', '-t', 's', out / 'on5xelte.dtb', tmu, 'compatible', 'samsung,exynos7570-tmu'])
    run(['fdtput', '-p', '-t', 'x', out / 'on5xelte.dtb', tmu, 'reg', '0', '10130000', '200'])
    run(['fdtput', '-p', '-t', 'x', out / 'on5xelte.dtb', tmu, '#thermal-sensor-cells', '0'])
    run(['fdtput', '-p', '-t', 's', out / 'on5xelte.dtb', tmu, 'status', 'okay'])
    # Firmware-provided seeds are one-boot data, never immutable package data.
    for prop in ['kaslr-seed', 'rng-seed']:
        present = subprocess.run(['fdtget', out / 'on5xelte.dtb', '/chosen', prop], capture_output=True)
        if present.returncode == 0:
            run(['fdtput', '-d', out / 'on5xelte.dtb', '/chosen', prop])
    # Consume only a passing static-tool artifact tied to this exact revision.
    tool_name = 'on5xelte-flash-tests-' + head
    deadline = time.monotonic() + 180
    selected = None
    while time.monotonic() < deadline:
        rows = json.loads(subprocess.check_output(['gh', 'api', f'repos/{repo}/actions/artifacts?per_page=100']))['artifacts']
        for row in rows:
            if row['expired'] or not row['name'].startswith('on5xelte-flash-tests-'):
                continue
            info = json.loads(subprocess.check_output(['gh', 'api', f'repos/{repo}/actions/runs/' + str(row['workflow_run']['id'])]))
            if info['conclusion'] != 'success':
                continue
            source = row['workflow_run']['head_sha']
            run(['git', 'fetch', '--depth=1', 'origin', source])
            unchanged = subprocess.run(['git', 'diff', '--quiet', source, head, '--',
                'scripts/ci/on5xelte-kexec-tools.py', 'scripts/ci/on5xelte-mkfs-runtime.py',
                'experiments/on5xelte-service/mkfs-runtime-lock.json']).returncode == 0
            if unchanged:
                selected = row; break
        if selected:
            break
        time.sleep(3)
    if not selected:
        raise SystemExit('Passing pinned static kexec artifact did not become available')
    tools = build / 'qualified-tools'; tools.mkdir()
    run(['gh', 'run', 'download', selected['workflow_run']['id'], '--repo', repo, '--name', selected['name'], '--dir', tools])
    binaries = list(tools.rglob('kexec'))
    if len(binaries) != 1:
        raise SystemExit('Expected one qualified static kexec binary')
    binary = binaries[0]
    proof = json.loads((binary.parent / 'provenance.json').read_text())
    if proof['source'] != '12469cc6e39de77bb31e1dadfbd10c5d0282d45b' or hashlib.sha256(binary.read_bytes()).hexdigest() != proof['binary_sha256']:
        raise SystemExit('Static kexec provenance differs')
    # Keep independent rootfs construction observable even when handoff fails.
    legacy = subprocess.run(list(map(str, ['python3', ROOT / 'scripts/ci/on5xelte-legacy-kexec-qemu.py', '--service', base,
         '--target-image', out / 'Image', '--kexec', binary, '--out', out / 'legacy-kexec-qemu'])))
    pmb_path, aports = build / 'pmbootstrap', build / 'pmaports'
    # Resolve current official edge for this new release, then pin its identities.
    pmb_commit = git_checkout('https://gitlab.nura.eco/nura/pmbootstrap.git', pmb_path, 'main')
    aports_commit = git_checkout('https://gitlab.nura.eco/nura/pmaports.git', aports, 'main')
    kernel = aports / 'device/testing/linux-validloader-on5xelte'; kernel.mkdir()
    with tarfile.open(kernel / 'kernel.tar.gz', 'w:gz') as tar:
        tar.add(out / 'Image', arcname='Image'); tar.add(out / 'kernel.config', arcname='config')
        tar.add(out / 'kernel.release', arcname='kernel.release')
        tar.add(out / 'kernel-root/lib', arcname='lib')
    checksum = hashlib.sha512((kernel / 'kernel.tar.gz').read_bytes()).hexdigest()
    (kernel / 'APKBUILD').write_text(f'''pkgname=linux-validloader-on5xelte
pkgver=7.4_rc5
pkgrel=0
pkgdesc="Qualified on5xelte mainline kernel for Nura"
url="https://nura.eco"
arch="aarch64"
license="GPL-2.0-only"
options="!check !strip !archcheck !tracedeps"
source="kernel.tar.gz"
package() {{
 install -Dm644 "$srcdir/Image" "$pkgdir/boot/vmlinuz"
 install -Dm644 "$srcdir/config" "$pkgdir/boot/config-validloader-on5xelte"
 mkdir -p "$pkgdir/usr/lib"
 cp -a "$srcdir/lib/modules" "$pkgdir/usr/lib/"
 install -Dm644 "$srcdir/kernel.release" "$pkgdir/usr/share/kernel/validloader-on5xelte/kernel.release"
}}
sha512sums="{checksum}  kernel.tar.gz"
''')
    device = aports / 'device/testing/device-samsung-on5xelte'; device.mkdir()
    deviceinfo = '''deviceinfo_format_version="0"
deviceinfo_name="Samsung Galaxy J5 Prime"
deviceinfo_manufacturer="Samsung"
deviceinfo_codename="samsung-on5xelte"
deviceinfo_year="2016"
deviceinfo_arch="aarch64"
deviceinfo_chassis="handset"
deviceinfo_drm="true"
deviceinfo_flash_method="none"
deviceinfo_generate_bootimg="false"
deviceinfo_screen_width="720"
deviceinfo_screen_height="1280"
deviceinfo_initfs_compression="gzip"
'''
    (device / 'deviceinfo').write_text(deviceinfo)
    (device / 'APKBUILD').write_text('''pkgname=device-samsung-on5xelte
pkgver=1
pkgrel=0
pkgdesc="Samsung Galaxy J5 Prime validloader adaptation"
url="https://nura.eco"
arch="aarch64"
license="GPL-2.0-only"
options="!check !archcheck"
depends="postmarketos-base linux-validloader-on5xelte python3 mesa-dri-gallium openssh fastfetch"
makedepends="devicepkg-dev"
source="deviceinfo"
build() { devicepkg_build "$startdir" "$pkgname"; }
package() { devicepkg_package "$startdir" "$pkgname"; }
sha512sums="''' + hashlib.sha512(deviceinfo.encode()).hexdigest() + '''  deviceinfo"
''')
    work = build / 'pmb-work'; work.mkdir(mode=0o700)
    work_version = subprocess.check_output(['python3', '-c', 'import pmb.config; print(pmb.config.work_version)'], cwd=pmb_path, text=True).strip()
    if not work_version.isdigit():
        raise SystemExit('Invalid pinned pmbootstrap work version')
    (work / 'version').write_text(work_version + '\n')
    (work / 'cache_git').mkdir(mode=0o700)
    cfg = build / 'pmbootstrap.cfg'
    cfg.write_text(f'''[pmbootstrap]
aports = {aports}
work = {build / 'pmb-work'}
device = samsung-on5xelte
kernel = none
ui = phosh
service_manager = systemd
user = user
hostname = nura-on5xelte
locale = en_US.UTF-8
timezone = Asia/Yekaterinburg
extra_space = 1024
build_pkgs_on_install = True
ssh_keys = False
ui_extras = False

[providers]

[mirrors]
''')
    pmb = ['python3', pmb_path / 'pmbootstrap.py', '--config', cfg, '--work', build / 'pmb-work',
           '--aports', aports, '--details-to-stdout', '-y']
    run([*pmb, 'build', '--arch', 'aarch64', 'linux-validloader-on5xelte'])
    run([*pmb, 'build', '--arch', 'aarch64', 'device-samsung-on5xelte'])
    run([*pmb, 'install', '--single-partition', '--no-sparse', '--filesystem', 'ext4', '--no-sshd', '--password', '147147'])
    export = build / 'export'; export.mkdir()
    run([*pmb, 'export', '--no-install', export]); run([*pmb, 'shutdown'])
    candidates = list(export.glob('*rootfs*.img')) + list(export.glob('*on5xelte*.img'))
    candidates = sorted({p.resolve() for p in candidates})
    candidates = [p for p in candidates if p.is_file() and p.stat().st_size > 64 << 20]
    if len(candidates) != 1:
        raise SystemExit('Expected exactly one exported ext4 rootfs image: ' + str(candidates))
    shutil.copyfile(candidates[0], out / 'rootfs.img')
    mount = build / 'rootfs-mount'; mount.mkdir()
    run(['sudo', 'mount', '-o', 'loop', out / 'rootfs.img', mount])
    try:
        for src, relative in [('nura-state.py', 'usr/libexec/validloader-state'), ('nura-boot-success.service', 'etc/systemd/system/nura-boot-success.service'), ('nura-boot-failure.service', 'etc/systemd/system/nura-boot-failure.service')]:
            target = mount / relative
            run(['sudo', 'install', '-Dm755' if src.endswith('.py') else '-Dm644', E / src, target])
        for src, relative in [('nura-usb.py', 'usr/libexec/nura-usb.py'),
                              ('nura-usb-control', 'usr/libexec/nura-usb-control'),
                              ('nura-usb.service', 'etc/systemd/system/nura-usb.service')]:
            run(['sudo', 'install', '-Dm644' if src.endswith('.service') else '-Dm755', E / src, mount / relative])
        run(['sudo', 'install', '-Dm755', ROOT / 'experiments/on5xelte-usb-ssh/validloader-find-udc', mount / 'usr/sbin/validloader-find-udc'])
        run(['sudo', 'mkdir', '-p', mount / 'etc/systemd/system/multi-user.target.wants',
             mount / 'usr/lib/NetworkManager/conf.d'])
        run(['sudo', 'ln', '-s', '../nura-usb.service', mount / 'etc/systemd/system/multi-user.target.wants/nura-usb.service'])
        run(['sudo', 'sh', '-c', 'printf "%s\\n" "[keyfile]" "unmanaged-devices=interface-name:vldusb0" > "$1/usr/lib/NetworkManager/conf.d/99-validloader-usb.conf"', 'sh', mount])
        run(['sudo', 'mkdir', '-p', mount / 'etc/systemd/system/graphical.target.wants'])
        run(['sudo', 'ln', '-s', '../nura-boot-success.service', mount / 'etc/systemd/system/graphical.target.wants/nura-boot-success.service'])
        run(['sudo', 'python3', ROOT / 'scripts/ci/on5xelte-nura-render-setup.py', '--root', mount])
        if not (mount / 'usr/bin/fastfetch').is_file():
            raise SystemExit('Required fastfetch binary absent from exported rootfs')
        # The deliberately small target kernel omits core dumps. Do not let
        # systemd repeatedly start a registrar for a nonexistent kernel API.
        for unit in ['systemd-coredump-register.service', 'systemd-coredumpd.service']:
            run(['sudo', 'mkdir', '-p', mount / ('etc/systemd/system/' + unit + '.d')])
            run(['sudo', 'sh', '-c', 'printf "%s\\n" "[Unit]" "ConditionPathExists=/proc/sys/kernel/core_pattern" > "$1"', 'sh', mount / ('etc/systemd/system/' + unit + '.d/kernel-support.conf')])
        # Cortex-A53 check executes target userspace only inside Actions.
        run(['sudo', 'cp', '/usr/bin/qemu-aarch64-static', mount / 'usr/bin/qemu-aarch64-static'])
        run(['sudo', 'chroot', mount, '/usr/bin/qemu-aarch64-static', '-cpu', 'cortex-a53', '/sbin/init', '--version'])
        run(['sudo', 'chroot', mount, '/usr/bin/qemu-aarch64-static', '-cpu', 'cortex-a53', '/usr/bin/fastfetch', '--version'])
        run(['sudo', 'rm', mount / 'usr/bin/qemu-aarch64-static'])
        package_versions = subprocess.check_output(['sudo', 'cat', mount / 'lib/apk/db/installed'])
        (out / 'installed-apk-db.txt').write_bytes(package_versions)
    finally:
        run(['sudo', 'umount', mount])
    # Reuse only the base's minimal busybox userspace, never its old /init.
    spec = importlib.util.spec_from_file_location('nura_ci_overlay', ROOT / 'scripts/ci/on5xelte-nura-initramfs.py')
    overlay = importlib.util.module_from_spec(spec); spec.loader.exec_module(overlay)
    initramfs, init_proof = overlay.build((base / 'kernel-input/original-initramfs.cpio.gz').read_bytes(), (E / 'nura-init').read_bytes())
    (out / 'initramfs').write_bytes(initramfs)
    (out / 'initramfs-proof.json').write_text(json.dumps(init_proof, indent=2) + '\n')
    provenance = {'source': head, 'linux': revision, 'kernel_release': release, 'pmbootstrap': pmb_commit,
                  'pmaports': aports_commit, 'channel': 'edge', 'service_run': a.service_run,
                  'initial_user': 'user', 'initial_password': '147147', 'SSH': 'disabled; user may enable',
                  'hardware_qualified': False}
    (out / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')
    # pmbootstrap has shut down and the exported image is independent. Reclaim
    # its chroots before the full-image nested-root fixture needs another copy.
    # --details-to-stdout deliberately disables pmbootstrap's log file.
    if (build / 'pmb-work/log.txt').is_file():
        run(['sudo', 'cp', build / 'pmb-work/log.txt', out / 'pmbootstrap.log'])
    run(['sudo', 'rm', '-rf', '--', build / 'pmb-work'])
    run(['python3', ROOT / 'scripts/ci/on5xelte-nura-userspace-qemu.py', '--service', base, '--payload', out])
    checksums = {}
    for path in out.iterdir():
        if path.is_file():
            h = hashlib.sha256()
            with path.open('rb') as f:
                while data := f.read(4 << 20):
                    h.update(data)
            checksums[path.name] = h.hexdigest()
    (out / 'SHA256SUMS').write_text(''.join(h + '  ' + n + '\n' for n, h in sorted(checksums.items())))
    if legacy.returncode:
        raise SystemExit('Explicit-DTB kexec gate failed; generated files remain quarantined artifacts')

if __name__ == '__main__':
    main()
