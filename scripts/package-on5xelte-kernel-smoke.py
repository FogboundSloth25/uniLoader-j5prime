#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Privately assemble the QEMU-gated kernel loader into a BOOT-only image."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import tarfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--reference-sha256', required=True)
    parser.add_argument('--artifact-dir', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    stamps = parser.add_mutually_exclusive_group()
    stamps.add_argument('--primary-entry-stamp', action='store_true',
                        help='Explicitly package the diagnostic kernel that intentionally holds at entry')
    stamps.add_argument('--pre-mmu-stamp', action='store_true',
                        help='Explicitly package the diagnostic that holds after CPU setup, before MMU enable')
    stamps.add_argument('--mmu-on-stamp', action='store_true',
                        help='Explicitly package the MMU-enabled mapped-framebuffer checkpoint')
    stamps.add_argument('--smp-verbose', action='store_true',
                        help='Explicitly package the audited early framebuffer and native SMP-logo kernel')
    args = parser.parse_args()
    diagnostic_stamp = args.primary_entry_stamp or args.pre_mmu_stamp or args.mmu_on_stamp
    artifact = args.artifact_dir.resolve()
    verified = set()
    for line in (artifact / 'SHA256SUMS').read_text().splitlines():
        checksum, name = line.split(None, 1)
        name = name.lstrip('* ')
        path = (artifact / name).resolve()
        if not path.is_relative_to(artifact) or not path.is_file():
            raise ValueError('Unsafe/missing artifact path')
        if hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise ValueError('Artifact checksum mismatch: ' + name)
        verified.add(name)
    if not {'manifest.json', 'uniLoader.bin', 'on5xelte-smoke.dtb'}.issubset(verified):
        raise ValueError('Missing required verified artifact files')
    manifest = json.loads((artifact / 'manifest.json').read_text())
    if manifest['target'] != 'SM-G570F/on5xelte' or manifest['qemu_handoff'] != 'PASS':
        raise ValueError('Wrong target or missing loader-mediated QEMU gate')
    if (manifest['kernel_input']['kernel_repository'] != 'torvalds/linux'
            or manifest['kernel_input']['kernel_tag'] != 'v7.4-rc5'
            or manifest['kernel_input']['kernel_commit'] != 'fe6ff8d5d675c01793b9f051d16055dd4aa75244'):
        raise ValueError('Unreviewed kernel revision')
    if args.primary_entry_stamp:
        patch = Path(__file__).resolve().parents[1] / 'experiments/on5xelte-entry-stamp/primary-entry-stamp.patch'
        if (manifest.get('purpose') != 'linux-primary-entry-stamp-hold-v1'
                or manifest.get('qemu_primary_entry_stamp') != 'PASS'
                or manifest.get('qemu_probe_disabled_init') != 'PASS'
                or manifest['kernel_input'].get('kernel_is_modified') is not True
                or manifest['kernel_input'].get('kernel_entry_patch_sha256') != hashlib.sha256(patch.read_bytes()).hexdigest()):
            raise ValueError('Unqualified primary-entry stamp experiment')
    elif args.pre_mmu_stamp:
        patch = Path(__file__).resolve().parents[1] / 'experiments/on5xelte-pre-mmu-stamp/pre-mmu-stamp.patch'
        if (manifest.get('purpose') != 'linux-pre-mmu-stamp-hold-v1'
                or manifest.get('qemu_pre_mmu_stamp') != 'PASS'
                or manifest.get('qemu_probe_disabled_init') != 'PASS'
                or manifest['kernel_input'].get('kernel_is_modified') is not True
                or manifest['kernel_input'].get('kernel_entry_patch_sha256') != hashlib.sha256(patch.read_bytes()).hexdigest()):
            raise ValueError('Unqualified pre-MMU stamp experiment')
    elif args.mmu_on_stamp:
        patch = Path(__file__).resolve().parents[1] / 'experiments/on5xelte-mmu-on-stamp/mmu-on-stamp.patch'
        if (manifest.get('purpose') != 'linux-mmu-on-stamp-hold-v1'
                or any(manifest.get(k) != 'PASS' for k in (
                    'qemu_mmu_on_stamp', 'qemu_phone_like_stamp',
                    'qemu_phone_like_init', 'qemu_probe_disabled_init'))
                or manifest['kernel_input'].get('kernel_is_modified') is not True
                or manifest['kernel_input'].get('kernel_entry_patch_sha256') != hashlib.sha256(patch.read_bytes()).hexdigest()):
            raise ValueError('Unqualified MMU-on stamp experiment')
    elif args.smp_verbose:
        patch = Path(__file__).resolve().parents[1] / 'experiments/on5xelte-smp-verbose/early-framebuffer.patch'
        if (manifest.get('purpose') != 'linux-smp-native-logo-early-fb-v1'
                or not manifest.get('qemu_smp_verbose', '').startswith('PASS:')
                or not manifest.get('qemu_cache_fixture', '').startswith('PASS:')
                or not manifest.get('qemu_entry_trace', '').startswith('PASS:')
                or manifest['kernel_input'].get('kernel_is_modified') is not True
                or manifest['kernel_input'].get('kernel_patch_sha256') != hashlib.sha256(patch.read_bytes()).hexdigest()
                or manifest.get('expected_online_CPUs') not in (1, 4)):
            raise ValueError('Unqualified SMP/native-logo/early-fb experiment')
    else:
        if not manifest.get('qemu_cache_fixture', '').startswith('PASS:'):
            raise ValueError('Missing cache-on handoff regression gate')
        if not manifest.get('qemu_entry_trace', '').startswith('PASS:'):
            raise ValueError('Missing deliberate first-Image exception observer gate')
    if manifest['network_or_SSH'] or manifest['kernel_input']['block_storage_support']:
        raise ValueError('Unexpected experiment scope')
    loader = (artifact / 'uniLoader.bin').read_bytes()
    if hashlib.sha256(loader).hexdigest() != manifest['raw_loader_sha256']:
        raise ValueError('Loader identity mismatch')
    if loader[56:60] != b'ARM\x64' or struct.unpack_from('<Q', loader, 8)[0] != 0x80000:
        raise ValueError('Wrong Samsung-facing ARM64 Image contract')
    if b'Booting kernel' not in loader or b'samsung-on5xelte' not in loader:
        raise ValueError('Missing kernel handoff/target markers')
    for name, data in manifest['embedded_payloads'].items():
        start, size = data['offset'], data['bytes']
        if start < 0 or start + size > len(loader):
            raise ValueError('Invalid embedded payload bounds: ' + name)
        if hashlib.sha256(loader[start:start + size]).hexdigest() != data['sha256']:
            raise ValueError('Embedded payload mismatch: ' + name)

    spec = importlib.util.spec_from_file_location('legacy', Path(__file__).with_name('package-on5xelte-diagnostic.py'))
    legacy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy)
    source = args.reference.read_bytes()
    if hashlib.sha256(source).hexdigest() != args.reference_sha256:
        raise ValueError('Private reference SHA-256 mismatch')
    header, original = legacy.unpack(source)
    parts = [loader, *original[1:]]
    header = bytearray(header)
    struct.pack_into('<I', header, 8, len(loader))
    header[576:608] = legacy.digest(parts) + b'\0' * 12
    result = bytes(header)
    for part in parts:
        result += part + b'\0' * (-len(part) % 2048)
    result += b'SEANDROIDENFORCE'
    if len(result) >= 33554432 - 4096:
        raise ValueError('BOOT partition margin exhausted')
    _, unpacked = legacy.unpack(result)
    if unpacked != parts:
        raise ValueError('Repack verification failed')
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=False)
    image = out / 'boot.img'
    image.write_bytes(result)
    archive = out / 'on5xelte-kernel-smoke.tar'
    with tarfile.open(archive, 'w', format=tarfile.USTAR_FORMAT) as tar:
        tar.add(image, arcname='boot.img')
    with tarfile.open(archive) as tar:
        if tar.getnames() != ['boot.img'] or tar.extractfile('boot.img').read() != result:
            raise ValueError('BOOT-only TAR verification failed')
    kernel_input = dict(manifest['kernel_input'])
    if diagnostic_stamp:
        if kernel_input['loader_project_commit'] != manifest['loader_commit']:
            kernel_input['baseline_kernel_project_commit'] = kernel_input['loader_project_commit']
        kernel_input['loader_project_commit'] = manifest['loader_commit']
        kernel_input['boundary'] = (manifest['boundary'] if (args.pre_mmu_stamp or args.mmu_on_stamp) else
                                    'QEMU actual entry stamp/hold and disabled-probe init control; no Samsung scanout qualification')
    report = {
        'target': 'SM-G570F/on5xelte',
        'purpose': manifest['purpose'] if (diagnostic_stamp or args.smp_verbose) else 'first Linux/Alpine init RAM-only test',
        'loader_commit': manifest['loader_commit'],
        'kernel_input': kernel_input,
        'boot_image_bytes': len(result),
        'boot_image_sha256': hashlib.sha256(result).hexdigest(),
        'retained_components': ['stock ramdisk', 'stock DTBH'],
        'stock_signature_retained': False,
        'qemu_loader_kernel_init': ('NOT EXPECTED: intentional diagnostic hold' if diagnostic_stamp else 'PASS'),
        'qemu_primary_entry_stamp': manifest.get('qemu_primary_entry_stamp', 'not this experiment'),
        'qemu_pre_mmu_stamp': manifest.get('qemu_pre_mmu_stamp', 'not this experiment'),
        'qemu_mmu_on_stamp': manifest.get('qemu_mmu_on_stamp', 'not this experiment'),
        'qemu_phone_like_stamp': manifest.get('qemu_phone_like_stamp', 'not this experiment'),
        'qemu_phone_like_init': manifest.get('qemu_phone_like_init', 'not this experiment'),
        'qemu_probe_disabled_init': manifest.get('qemu_probe_disabled_init', 'not this experiment'),
        'phone_kernel_boot_tested': False,
        'network_or_SSH': False, 'block_storage_support': False,
        'physical_marker': manifest['physical_marker'], 'write_scope': ['BOOT'],
        'entry_trace': manifest.get('qemu_entry_trace', 'Unchanged baseline loader; diagnostic kernel checkpoint'),
        'entry_trace_boundary': manifest.get('entry_trace_boundary', manifest.get('boundary')),
        'private_packaging': True,
    }
    if args.smp_verbose:
        report.update(expected_online_CPUs=manifest['expected_online_CPUs'],
                      qemu_smp_verbose=manifest['qemu_smp_verbose'],
                      native_Tux_count='automatic from online CPUs; never forced to four',
                      early_framebuffer='validated Normal-NC bootconsole before SMP, explicit stop before fbcon')
    (out / 'package-manifest.json').write_text(json.dumps(report, indent=2) + '\n')
    if args.primary_entry_stamp:
        (out / 'READ-ME.txt').write_text(
            'DIAGNOSTIC BOOT: Linux7.4-rc5 actual primary_entry stamp then INTENTIONAL HOLD.\n'
            'Expected: LINUX ENTERED inside a magenta frame. No Alpine boot is expected.\n'
            'QEMU checked full framebuffer RAM bytes, held CPU PC and x0-x3. Probe-disabled control reached Alpine init.\n'
            'QEMU does not emulate Samsung scanout; physical entry/visibility remain untested.\n'
            'Original Alpine initramfs and phone DT unchanged. No storage/network/SSH added.\n'
            'Notify operator to enter Download Mode; fresh target/PIT preflight; write BOOT only.\n'
            'Observe for at most one minute, photograph screen then return to TWRP.\n')
    elif args.pre_mmu_stamp:
        (out / 'READ-ME.txt').write_text(
            'DIAGNOSTIC BOOT: Linux7.4-rc5 after __cpu_setup, before __primary_switch, then INTENTIONAL HOLD.\n'
            'Expected: MMU PREPARED inside a cyan frame. Actual MMU enable and Alpine boot are not reached.\n'
            'The previous primary-entry hold is absent; Image branch placement is verified against built symbols.\n'
            'QEMU checked exact pixels, held PC, prepared SCTLR/live FDT/boot-mode registers and saved boot_args.\n'
            'NOP-only disabled-probe control reached Alpine init and left reserved framebuffer unchanged.\n'
            'QEMU does not emulate Samsung scanout; physical later-boundary visibility remains untested.\n'
            'validloader banner/tagline included; original Alpine initramfs and phone DT unchanged.\n'
            'No storage/network/SSH added. Fresh Download Mode and PIT preflight; write BOOT only.\n'
            'Observe at most one minute, photograph marker/last lines, then return to TWRP.\n')
    elif args.mmu_on_stamp:
        (out / 'READ-ME.txt').write_text(
            'DIAGNOSTIC BOOT: Linux7.4-rc5 after __enable_mmu, then INTENTIONAL HOLD.\n'
            'Expected: MMU ENABLED inside a green frame. Later kernel/Alpine boot not reached.\n'
            'Drawing pages have a narrow privileged RW/XN Normal-NC identity map.\n'
            'QEMU ran actual validloader with the enabled phone Image/initramfs, verified MMU/PTEs/pixels/PC.\n'
            'Both cache-on and production-like header/address/cache-off controls reached real Alpine init.\n'
            'Generic virt/PL011 is used; Samsung board, firmware and scanout are not emulated.\n'
            'validloader branding and original Alpine/phone DT retained. No storage/network/SSH added.\n'
            'Notify operator before Download Mode; fresh target/PIT preflight; write BOOT only.\n'
            'Observe at most one minute, photograph marker/last lines, then return to TWRP.\n')
    elif args.smp_verbose:
        (out / 'READ-ME.txt').write_text(
            'BOOT-only early framebuffer/native Tux test; expected CPUs=' + str(manifest['expected_online_CPUs']) + '.\n'
            'Linux7.4-rc5 with reviewed optional target framebuffer patch; no EFI screen_info invented.\n'
            'Early text before SMP, native Tux count from online CPUs, then extended Alpine-based test init.\n'
            'Both verified RAM banks and every firmware reservation are retained.\n'
            'QEMU verifies software/PTE/pixels/controls, not Samsung firmware CPU_ON or panel/cache hardware.\n'
            'Notify before every BOOT-only write. If reachable, use adb reboot download, then fresh PIT gate.\n'
            'Observe at most one minute; photograph early logs/Tux/CPU masks and return to TWRP for readback.\n'
            'No network, SSH, storage or power-management enablement is included.\n')
    else:
        (out / 'READ-ME.txt').write_text(
            'BOOT-only first kernel/Alpine init test for SM-G570F. Phone kernel boot UNTESTED.\n'
            'QEMU loader -> kernel -> Alpine init passed. This does not emulate Samsung hardware.\n'
            'Expected physical marker: ON5XELTE ALPINE INIT REACHED.\n'
            'No network, SSH or block storage in this first experiment. No persistent mounts.\n'
            'Notify operator before Download Mode. Verify target/PIT again; write BOOT only.\n'
            'Observe at most one minute, record screen, then return to TWRP.\n'
            'Known-good diagnostic and original stock BOOT remain recovery references.\n')
    (out / 'SHA256SUMS').write_text(''.join(
        hashlib.sha256(p.read_bytes()).hexdigest() + '  ' + p.name + '\n'
        for p in sorted(out.iterdir()) if p.is_file() and p.name != 'SHA256SUMS'))
    print('Verified embedded payloads, legacy image ID, unchanged stock components, partition margin and BOOT-only TAR.')


if __name__ == '__main__':
    main()
