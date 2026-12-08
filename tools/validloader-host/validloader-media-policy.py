#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Prepare an owner-signed, explicitly scoped worn-eMMC policy; never deploys."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
from pfm_protocol import canonical, ed25519_sign, ProtocolError
from wear_policy import DOMAIN, match_card

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('scope', choices=['userdata-filesystem', 'pfm-single-write'])
    p.add_argument('--identity', type=Path, required=True, help='Authenticated PFM info JSON with media CID/health/boot_id')
    p.add_argument('--signing-key', type=Path, required=True, help='Existing owner programmer-signing key, kept on the host')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--acknowledge-end-of-life-emmc', action='store_true', required=True)
    p.add_argument('--target', help='Exact MMC node for a single raw transaction')
    p.add_argument('--input', type=Path)
    p.add_argument('--offset', type=lambda x: int(x, 0), default=0)
    a = p.parse_args(); os.umask(0o077)
    info = json.loads(a.identity.read_text()); card = info['media']
    value = {'version': 1, 'board': 'samsung,on5xelte', **{k: card[k] for k in ['cid', 'life_time', 'pre_eol']},
             'nonce': secrets.token_hex(16), 'scope': a.scope}
    match_card(value, card)
    if a.scope == 'userdata-filesystem':
        value['partition'] = 'mmcblk0p24'
    else:
        if not a.target or not re.fullmatch(r'mmcblk0(?:p[1-9][0-9]*|boot[01])?', a.target) or not a.input:
            raise ProtocolError('A single-write permit needs --target exact-node and --input')
        if a.offset < 0 or a.offset % 512:
            raise ProtocolError('Offset must be a nonnegative sector boundary')
        h = hashlib.sha256(); size = 0
        with a.input.open('rb') as f:
            while data := f.read(4 << 20):
                h.update(data); size += len(data)
        if not 0 < size <= 64 << 20:
            raise ProtocolError('Permit authorizes one bounded transaction, at most 64 MiB')
        h.update(bytes(-size % 512))
        if type(info.get('uptime_seconds')) is not int or info['uptime_seconds'] < 0:
            raise ProtocolError('Authenticated device uptime is required for a boot-bound permit')
        value.update(boot_id=info['boot_id'], expires=info['uptime_seconds'] + 3600,
                     target=a.target, offset=a.offset, length=(size+511)//512*512, sha256=h.hexdigest())
    signature = ed25519_sign(DOMAIN + canonical(value), a.signing_key)
    with a.out.open('x') as f:
        json.dump({'payload': value, 'signature': base64.b64encode(signature).decode()}, f, indent=2)
        f.write('\n'); f.flush(); os.fsync(f.fileno())
    print(json.dumps({'prepared': str(a.out), 'scope': a.scope, 'deployed': False,
                      'notice': 'Policy preparation is not authorization to deploy it. No device action performed.'}))

if __name__ == '__main__':
    main()
