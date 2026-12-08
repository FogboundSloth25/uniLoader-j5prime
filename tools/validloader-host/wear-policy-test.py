#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Native cryptographic acceptance for media policy, never opens block devices."""
from pathlib import Path
import base64
import json
import subprocess
import tempfile
from pfm_protocol import canonical, ed25519_sign
from wear_policy import DOMAIN, userdata_allowed, single_write_allowed, signed_payload

def rejects(fn):
    try:
        fn()
    except (OSError, ValueError):
        return
    raise AssertionError('Required refusal did not occur')

def main():
    with tempfile.TemporaryDirectory(prefix='media-policy-') as tmp:
        root = Path(tmp); key = root/'key'; pub = root/'pub'
        subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',key],check=True,capture_output=True)
        subprocess.run(['openssl','pkey','-in',key,'-pubout','-out',pub],check=True,capture_output=True)
        card = {'cid':'1'*32, 'life_time':['0x0b','0x0b'], 'pre_eol':'0x01'}
        def sign(value): return {'payload':value, 'signature':base64.b64encode(ed25519_sign(DOMAIN+canonical(value),key)).decode()}
        base = {'version':1, 'board':'samsung,on5xelte', **card, 'nonce':'2'*32}
        path=root/'policy'; rejects(lambda:userdata_allowed(card,path,pub))
        fs={**base,'scope':'userdata-filesystem','partition':'mmcblk0p24'}; path.write_text(json.dumps(sign(fs)))
        userdata_allowed(card,path,pub)
        rejects(lambda:userdata_allowed({**card,'cid':'3'*32},path,pub))
        rejects(lambda:userdata_allowed({**card,'pre_eol':'0x02'},path,pub))
        value={**base,'scope':'pfm-single-write','boot_id':'fixture-boot','expires':1500,'target':'mmcblk0p10',
               'offset':0,'length':512,'sha256':'a'*64}
        def allowed(envelope, boot='fixture-boot', off=0, length=512, digest='a'*64, now=1000):
            return single_write_allowed(envelope,pub,card,boot,{'node':'mmcblk0p10'},off,length,digest,root,now=now)
        rejects(lambda:allowed(sign(fs)))
        path.write_text(json.dumps(sign(value))); rejects(lambda:userdata_allowed(card,path,pub))
        for kw in [{'boot':'another-boot'},{'off':512},{'length':1024},{'digest':'b'*64},{'now':1501}]:
            rejects(lambda kw=kw:allowed(sign(value),**kw))
        tampered=sign(value);tampered['payload']={**value,'target':'mmcblk0p11'}
        rejects(lambda:allowed(tampered))
        rejects(lambda:signed_payload(sign({**fs,'version':True}),pub))
        allowed(sign(value)); rejects(lambda:allowed(sign(value)))
        assert len(list((root/'used-wear-permits').iterdir()))==1
        userdata_allowed({'cid':'0'*32,'life_time':['0x01','0x0a'],'pre_eol':'0x01'},root/'absent',pub)
    print(json.dumps({'result':'PASS','checks':['default worn-media refusal','actual Ed25519 policy verification',
          'CID and exact accepted health binding','filesystem policy cannot authorize raw PFM and reverse',
          'boot expiry partition range and hash binding','tampered signature refused','strict integer version',
          'single transaction replay refused','healthy-card behavior preserved'],'phone_actions':[]}))

if __name__=='__main__':main()
