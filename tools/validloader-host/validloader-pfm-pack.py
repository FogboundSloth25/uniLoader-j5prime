#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
import argparse,os
from pathlib import Path
from pfm_protocol import pack_programmer,unpack_programmer,sha
p=argparse.ArgumentParser(description='Sign a separate AArch64 programmer container');p.add_argument('--elf',type=Path,required=True);p.add_argument('--signing-key',type=Path,required=True);p.add_argument('--public-key',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
os.umask(0o077);data=pack_programmer(a.elf.read_bytes(),a.signing_key);unpack_programmer(data,a.public_key)
with a.out.open('xb')as f:f.write(data)
print(sha(data)+'  '+str(a.out))
