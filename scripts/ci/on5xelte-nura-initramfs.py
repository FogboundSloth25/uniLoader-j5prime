#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Replace only the original /init; preserve all other newc records verbatim."""
from pathlib import Path
import gzip
import hashlib
import importlib.util
import stat

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('nura_newc', ROOT / 'scripts/ci/on5xelte-usb-rootfs.py')
newc = importlib.util.module_from_spec(spec); spec.loader.exec_module(newc)

def build(original, entry):
    if not entry.startswith(b'#!/bin/sh\n'):
        raise ValueError('Expected the target shell init')
    raw, trailer, records = newc.records(original)
    old = records.get('init')
    if old is None or not stat.S_ISREG(old['fields'][1]) or old['fields'][4] != 1:
        raise ValueError('Expected exactly one regular, unlinked original init')
    fields = old['fields'].copy()
    fields[1] = stat.S_IFREG | 0o755
    fields[2:4] = [0, 0]
    fields[5] = 0
    fields[6] = len(entry)
    fields[11] = len(b'init\0')
    item = b'070701' + b''.join(f'{v:08x}'.encode() for v in fields) + b'init\0'
    item += bytes(-len(item) % 4)
    item += entry
    item += bytes(-len(item) % 4)
    data = b''.join(item if name == 'init' else value['raw'] for name, value in records.items())
    result = gzip.compress(data + raw[trailer:], compresslevel=9, mtime=0)
    _, _, check = newc.records(result)
    assert set(check) == set(records)
    assert check['init']['data'] == entry and check['init']['fields'][1] == stat.S_IFREG | 0o755
    assert all(check[n]['raw'] == r['raw'] for n, r in records.items() if n != 'init')
    return result, {'base_sha256': hashlib.sha256(original).hexdigest(),
                    'init_sha256': hashlib.sha256(entry).hexdigest(),
                    'result_sha256': hashlib.sha256(result).hexdigest(),
                    'other_records_preserved': len(records) - 1, 'init_replaced': True}
