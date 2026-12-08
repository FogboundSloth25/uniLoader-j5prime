#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Configure the exported image after greetd's environment boundary."""
from pathlib import Path
import argparse

SOURCE = Path(__file__).resolve().parents[2] / 'experiments/on5xelte-service/nura-render-environment'
WRAPPERS = ['usr/libexec/phrog-greetd-session', 'usr/bin/phosh-session']

def configure(root):
    root = root.resolve()
    if root == Path('/'):
        raise ValueError('Refusing to configure the build host')
    target = root / 'usr/libexec/nura-render-environment'
    target.write_bytes(SOURCE.read_bytes()); target.chmod(0o644)
    include = '. /usr/libexec/nura-render-environment\n'
    for name in WRAPPERS:
        path = root / name
        text = path.read_text()
        first, sep, rest = text.partition('\n')
        if not sep or first not in ['#!/bin/bash', '#!/bin/sh']:
            raise ValueError('Unrecognized session wrapper: ' + name)
        if include not in text:
            path.write_text(first + '\n' + include + rest)
    env = root / 'etc/environment'
    lines = env.read_text().splitlines() if env.exists() else []
    keys = {'LIBGL_ALWAYS_SOFTWARE', 'WLR_RENDERER_ALLOW_SOFTWARE', 'WLR_RENDERER', 'GSK_RENDERER'}
    lines = [line for line in lines if line.split('=', 1)[0] not in keys]
    env.write_text('\n'.join([*lines, 'GSK_RENDERER=cairo']) + '\n')

if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('--root', type=Path, required=True)
    configure(p.parse_args().root)
