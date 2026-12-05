#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build userspace diagnostics. All QEMU execution belongs to Actions."""
from pathlib import Path
import argparse,hashlib,json,os,subprocess
ROOT=Path(__file__).resolve().parents[2]
def run(args,**kwargs):return subprocess.run(args,check=True,**kwargs)
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--native-only',action='store_true');a=p.parse_args();out=a.out.resolve();out.mkdir(parents=True,exist_ok=True)
 source=ROOT/'experiments/on5xelte-lab/validloader-lab.c';font=ROOT/'include/lib/video/font.h'
 flags=['-std=c11','-O2','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-I'+str(font.parent)]
 native=out/'validloader-lab-native';arm=out/'validloader-lab'
 run(['cc',*flags,str(source),'-o',str(native)])
 screenshots=out/'preview';screenshots.mkdir(exist_ok=True)
 result=run([str(native),'--self-test',str(screenshots)],capture_output=True,text=True);(out/'native-self-test.txt').write_text(result.stdout)
 if a.native_only:
  print('Native decoder/render PASS; ARM64 compilation and QEMU deferred to Actions');return
 run(['aarch64-linux-gnu-gcc',*flags,'-static','-s','-march=armv8-a','-mbranch-protection=none',str(source),'-o',str(arm)])
 elf=run(['aarch64-linux-gnu-readelf','-h','-l',str(arm)],capture_output=True,text=True).stdout
 assert 'AArch64' in elf and 'INTERP' not in elf; (out/'elf.txt').write_text(elf)
 if os.environ.get('GITHUB_ACTIONS')=='true':
  sanitized=out/'validloader-lab-sanitize'
  run(['cc',*flags,'-g','-fsanitize=address,undefined',str(source),'-o',str(sanitized)])
  result=run([str(sanitized),'--self-test'],capture_output=True,text=True);(out/'sanitized-self-test.txt').write_text(result.stdout)
  result=run(['qemu-aarch64','-cpu','cortex-a53',str(arm),'--self-test'],capture_output=True,text=True);(out/'arm64-self-test.txt').write_text(result.stdout)
 else:(out/'arm64-self-test.txt').write_text('NOT RUN: QEMU is restricted to GitHub Actions.\n')
 provenance={'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'font_sha256':hashlib.sha256(font.read_bytes()).hexdigest(),'binary_sha256':hashlib.sha256(arm.read_bytes()).hexdigest(),'native_decoder':'PASS','ARM64_decoder':'PASS' if os.environ.get('GITHUB_ACTIONS')=='true' else 'pending Actions','preview_scope':'Actual renderer with unavailable hardware; no physical acceptance'}
 (out/'provenance.json').write_text(json.dumps(provenance,indent=2)+'\n')
 print(json.dumps(provenance))
if __name__=='__main__':main()
