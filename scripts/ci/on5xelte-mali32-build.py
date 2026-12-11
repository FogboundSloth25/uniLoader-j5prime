#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actions-only Android ARMv7/API26 ELF; proprietary input is never uploaded."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('Cross builds belong to GitHub Actions')
    parser = argparse.ArgumentParser()
    parser.add_argument('--ndk', type=Path, required=True)
    args = parser.parse_args()
    properties = (args.ndk / 'source.properties').read_text()
    if 'Pkg.Revision = 27.2.12479018' not in properties:
        raise SystemExit('Unexpected NDK revision')
    binaries = args.ndk / 'toolchains/llvm/prebuilt/linux-x86_64/bin'
    compiler = binaries / 'armv7a-linux-androideabi26-clang'
    source = ROOT / 'experiments/on5xelte-service/mali32-probe.c'
    out = ROOT / 'dist/mali32'
    out.mkdir(parents=True, exist_ok=True)
    target = out / 'mali32-probe'
    command = [str(compiler), '-O2', '-g', '-Wall', '-Wextra', '-Werror',
               '-fstack-protector-strong', '-D_FORTIFY_SOURCE=2', '-fPIE', '-pie',
               '-Wl,-z,relro,-z,now', str(source), '-ldl', '-o', str(target)]
    subprocess.run(command, check=True)
    report = subprocess.check_output([binaries / 'llvm-readelf', '-h', '-l', '-d', target], text=True)
    (out / 'elf.txt').write_text(report)
    data = target.read_bytes()
    if data[:5] != b'\x7fELF\x01' or int.from_bytes(data[18:20], 'little') != 40:
        raise SystemExit('Probe is not ELF32 ARM')
    if '/system/bin/linker]' not in report:
        raise SystemExit('Expected Android ARM32 interpreter')
    needed = [line for line in report.splitlines() if '(NEEDED)' in line]
    if not needed or any(not any('[' + name + ']' in line for name in ['libc.so', 'libdl.so'])
                         for line in needed):
        raise SystemExit('Unexpected dynamic dependency')
    result = {
        'git_revision': os.environ.get('GITHUB_SHA'), 'ndk': '27.2.12479018',
        'target': 'armv7a-linux-androideabi26',
        'compiler_version': subprocess.check_output([compiler, '--version'], text=True),
        'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
        'binary_sha256': hashlib.sha256(data).hexdigest(), 'binary_bytes': len(data),
        'command': command,
        'static_validation': 'PASS: ELF32 ARM, Android linker, libc/libdl only',
        'runtime': 'NOT RUN: needs stock Bionic closure and compatible kbase on real hardware',
        'gpu_acceptance': 'Mali-T720 GL identity, real GLES >=3.1 context, pixel readback and compute SSBO result',
        'deployment': 'Not installed. No stock binary is included in this artifact.',
    }
    (out / 'build.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
