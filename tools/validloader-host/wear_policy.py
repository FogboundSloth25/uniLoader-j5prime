# SPDX-License-Identifier: GPL-2.0-only
"""Owner-signed, CID-bound media policy; no implicit end-of-life override."""
import base64
import os
from pathlib import Path
import re
import time
from pfm_protocol import ProtocolError, canonical, decode_json, ed25519_verify

DOMAIN = b'VALIDLOADER-MEDIA-WRITE-POLICY-v1\0'
KEY = Path('/etc/validloader-pfm/programmer-signing.pub.pem')
USERDATA_POLICY = Path('/etc/validloader-pfm/userdata-write-policy.json')

def card_identity(root=Path('/sys/class/block/mmcblk0/device')):
    return {'cid': (root / 'cid').read_text().strip().lower(),
            'life_time': (root / 'life_time').read_text().lower().split(),
            'pre_eol': (root / 'pre_eol_info').read_text().strip().lower()}

def healthy(card):
    life = card['life_time']
    return len(life) == 2 and all(x in [f'0x{n:02x}' for n in range(1, 11)] for x in life) and card['pre_eol'] == '0x01'

def signed_payload(envelope, key=KEY):
    if not isinstance(envelope, dict) or set(envelope) != {'payload', 'signature'}:
        raise ProtocolError('Invalid signed media policy')
    payload = envelope['payload']
    if not isinstance(payload, dict) or len(canonical(payload)) > 4096 or not isinstance(envelope['signature'], str):
        raise ProtocolError('Invalid media policy payload')
    signature = base64.b64decode(envelope['signature'], validate=True)
    ed25519_verify(DOMAIN + canonical(payload), signature, key)
    if (type(payload.get('version')) is not int or payload['version'] != 1 or
        payload.get('board') != 'samsung,on5xelte' or not isinstance(payload.get('cid'), str) or
        not re.fullmatch('[0-9a-f]{32}', payload['cid']) or not isinstance(payload.get('nonce'), str) or
        not re.fullmatch('[0-9a-f]{32}', payload['nonce'])):
        raise ProtocolError('Invalid media policy identity')
    return payload

def match_card(payload, card):
    if (payload['cid'] != card['cid'] or payload.get('life_time') != card['life_time'] or
        payload.get('pre_eol') != card['pre_eol'] or card['life_time'] != ['0x0b', '0x0b'] or card['pre_eol'] != '0x01'):
        raise ProtocolError('Media policy does not match the explicitly accepted worn card')

def userdata_allowed(card, path=USERDATA_POLICY, key=KEY):
    if healthy(card):
        return
    if path.is_symlink() or not path.is_file():
        raise ProtocolError('eMMC health blocks automatic writes; signed USERDATA policy is absent')
    payload = signed_payload(decode_json(path.read_bytes()), key)
    if set(payload) != {'version', 'board', 'cid', 'life_time', 'pre_eol', 'nonce', 'scope', 'partition'} or \
       payload['scope'] != 'userdata-filesystem' or payload['partition'] != 'mmcblk0p24':
        raise ProtocolError('Media policy does not authorize USERDATA filesystem operation')
    match_card(payload, card)

def single_write_allowed(envelope, key, card, boot_id, row, offset, length, sha256, state, now=None):
    payload = signed_payload(envelope, key)
    expected = {'version', 'board', 'cid', 'life_time', 'pre_eol', 'nonce', 'scope', 'boot_id',
                'expires', 'target', 'offset', 'length', 'sha256'}
    now = int(time.monotonic()) if now is None else now
    if set(payload) != expected or payload['scope'] != 'pfm-single-write':
        raise ProtocolError('Media policy does not authorize a PFM transaction')
    match_card(payload, card)
    if (payload['boot_id'] != boot_id or type(payload['expires']) is not int or not now <= payload['expires'] <= now + 86400 or
        payload['target'] != row['node'] or type(payload['offset']) is not int or payload['offset'] != offset or
        type(payload['length']) is not int or payload['length'] != length or payload['sha256'] != sha256):
        raise ProtocolError('PFM permit boot, lifetime, partition, range or digest differs')
    used = Path(state) / 'used-wear-permits'; used.mkdir(mode=0o700, exist_ok=True)
    # A used permit survives service/USB reconnects in /run. Reboot changes boot_id.
    try:
        fd = os.open(used / payload['nonce'], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        raise ProtocolError('PFM media permit already consumed; inspect status before another write')
    with os.fdopen(fd, 'w') as f:
        f.write(sha256 + '\n'); f.flush(); os.fsync(f.fileno())
    fd = os.open(used, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
