#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Test real persistent-state migration on isolated ordinary directories."""
from pathlib import Path
import importlib.util
import json
import os
import tempfile

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('nura_state_fixture', ROOT / 'experiments/on5xelte-service/nura-state.py')
state = importlib.util.module_from_spec(spec); spec.loader.exec_module(state)

def main():
    with tempfile.TemporaryDirectory(prefix='nura-state-fixture-') as tmp:
        root = Path(tmp); state.BASE = root / 'nura'
        for d in ['system', 'staging', 'state']:
            (state.BASE / d).mkdir(parents=True)
        defaults, home, var = [root / n for n in ['etc', 'home', 'var']]
        defaults.mkdir(); (home / 'user').mkdir(parents=True); (var / 'AccountsService').mkdir(parents=True)
        (home / 'user/private').write_text('retained user data'); (home / 'user/private').chmod(0o640)
        (var / 'AccountsService/user').write_text('initial account settings')
        for name in ['default', 'custom', 'obsolete']:
            (defaults / name).write_text(name + '-v1')
        one, two, old = '1'*64, '2'*64, '3'*64
        (state.BASE / 'system' / one).mkdir(); state.prepare(one, defaults, home, var)
        assert (state.BASE / 'data/home/user/private').read_text() == 'retained user data'
        assert (state.BASE / 'data/home/user/private').stat().st_mode & 0o777 == 0o640
        assert (state.BASE / 'data/AccountsService/user').read_text() == 'initial account settings'
        (state.BASE / 'data/etc/custom').write_text('my custom setting')
        outside = root / 'outside'; outside.mkdir(); (outside / 'setting').write_text('must not change')
        (state.BASE / 'data/etc/feature').symlink_to(outside, target_is_directory=True)
        (defaults / 'feature').mkdir(); (defaults / 'feature/setting').write_text('new default')
        (defaults / 'default').write_text('default-v2'); (defaults / 'custom').write_text('custom-v2')
        (defaults / 'obsolete').unlink(); (defaults / 'added').write_text('new setting')
        (state.BASE / 'system' / two).mkdir(); state.prepare(two, defaults, home, var)
        data = state.BASE / 'data'
        assert (data / 'etc/default').read_text() == 'default-v2'
        assert (data / 'etc/custom').read_text() == 'my custom setting'
        assert not (data / 'etc/obsolete').exists() and (data / 'etc/added').read_text() == 'new setting'
        assert (outside / 'setting').read_text() == 'must not change'
        state.prepare(two, defaults, home, var)
        assert (data / 'home/user/private').read_text() == 'retained user data'
        for identity in [one, old]:
            p = state.BASE / 'staging' / identity; p.mkdir()
            (p / 'journal.json').write_text(json.dumps({'state': 'committed', 'base': None}))
        (state.BASE / 'system' / old).mkdir()
        pending = state.BASE / 'staging' / ('4'*64); pending.mkdir()
        (pending / 'journal.json').write_text(json.dumps({'state': 'receiving', 'base': {'id': one}}))
        state.cleanup_old(two)
        assert (state.BASE / 'system' / two).is_dir() and (state.BASE / 'system' / one).is_dir()
        assert not (state.BASE / 'system' / old).exists() and pending.is_dir()
        assert not (state.BASE / 'staging' / old).exists()
    print(json.dumps({'result': 'PASS', 'checks': ['initial home mode and contents', 'initial app state',
          'three-way defaults migration', 'custom settings retained', 'obsolete unchanged defaults removed',
          'no write through a modified directory symlink', 'idempotent same-build prepare',
          'old committed versions reclaimed; incomplete update and base retained'], 'phone_actions': []}))

if __name__ == '__main__':
    main()
