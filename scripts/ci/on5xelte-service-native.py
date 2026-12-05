#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compile actual service userspace; native tests here, all QEMU only in Actions."""
from pathlib import Path
import argparse,hashlib,json,os,subprocess,tempfile
ROOT=Path(__file__).resolve().parents[2]
E=ROOT/'experiments/on5xelte-service'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def run(argv,**kw):return subprocess.run(argv,check=True,**kw)
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args();out=a.out.resolve();out.mkdir(parents=True,exist_ok=True)
 preview=out/'preview';preview.mkdir(exist_ok=True)
 flags=['-std=c11','-O2','-Wall','-Wextra','-Werror','-I'+str(ROOT/'include')]
 source=E/'validloader-service.c';native=out/'validloader-service-native';run(['cc',*flags,str(source),'-o',str(native)])
 result=run([str(native),'--self-test',str(preview)],capture_output=True,text=True);(out/'native-self-test.txt').write_text(result.stdout)
 source_kexec=E/'validloader-kexec.c';kexec=out/'validloader-kexec-native';run(['cc',*flags,str(source_kexec),'-o',str(kexec)])
 with tempfile.TemporaryDirectory(prefix='service-kexec-inputs-') as tmp:
  d=Path(tmp);image=d/'Image';ramdisk=d/'initrd';ramdisk.write_bytes(b'test initramfs; format deliberately not part of Image-header inspection')
  for blob,ok in [(b'bad',False),(bytes(64),False),(bytes(56)+b'ARM\x64'+bytes(4),True)]:
   image.write_bytes(blob);r=subprocess.run([str(kexec),'--inspect',str(image),str(ramdisk)],capture_output=True,text=True)
   assert (r.returncode==0)==ok,(r.returncode,r.stderr)
  (d/'link').symlink_to(image)
  assert subprocess.run([str(kexec),'--inspect',str(d/'link'),str(ramdisk)],capture_output=True).returncode!=0
  assert subprocess.run([str(kexec),'invalid'],capture_output=True).returncode==2
 # Exercise real loader simplefb.c, with owned memory substituting scanout.
 fixture=out/'loader-render-fixture.c'
 fixture.write_text('''#include <assert.h>\n#include <stdint.h>\n#include <stdlib.h>\n#include <stdio.h>\n#include <stdarg.h>\n#define CONFIG_CENTERED_SPLASH 1\n#include "'''+str(ROOT/'lib/simplefb/simplefb.c')+'''"\nstatic unsigned registrations;\nvoid console_register(const struct console *c){(void)c;registrations++;}\nvoid printk(int level,const char *fmt,...){(void)level;(void)fmt;}\nint main(void){\n const int width=720,height=1280;size_t bytes=(size_t)width*height*4;\n unsigned char *memory=malloc(bytes+128);assert(memory);memset(memory,0xa5,bytes+128);\n struct video_info info={.format=FB_FORMAT_ARGB8888,.width=width,.height=height,.stride=4,.address=memory+64};\n assert(!simplefb_probe(&info));assert(!registrations);\n for(int i=0;i<64;i++)assert(memory[i]==0xa5 && memory[bytes+64+i]==0xa5);\n struct validloader_splash_box b;assert(!validloader_splash_layout(width,height,&b));\n unsigned white=0;for(int y=0;y<height;y++)for(int x=0;x<width;x++){\n  uint32_t actual=((uint32_t*)(memory+64))[y*width+x],expected=0xff000000;\n  if(x>=b.x && x<b.x+b.width && y>=b.y && y<b.y+b.height){int dx=(x-b.x)/b.scale,dy=(y-b.y)/b.scale;\n   if(letters[font_index(VALIDLOADER_SPLASH_TEXT[dx/FONTW])][dy]&(0x80U>>(dx%FONTW)))expected=0xffffffff;}\n  assert(actual==expected);white+=actual==0xffffffff;\n }assert(white>1000);free(memory);puts("ACTUAL_LOADER_SPLASH=PASS guard bytes/centered glyphs/no fb printk registration");return 0;}\n''')
 fixture_bin=out/'loader-render-fixture';run(['cc',*flags,'-Wno-builtin-declaration-mismatch','-idirafter',str(ROOT/'lib/unic'),str(fixture),'-o',str(fixture_bin)])
 result=run([str(fixture_bin)],capture_output=True,text=True);(out/'loader-self-test.txt').write_text(result.stdout)
 proof={'result':'PASS','native_service':'PASS','actual_loader_renderer':'PASS','Image_header_inspection':'PASS; valid/short/bad-magic/symlink; no kexec syscall executed on host','sources':{str(f.relative_to(ROOT)):sha(f) for f in [source,source_kexec,ROOT/'lib/simplefb/simplefb.c',ROOT/'include/lib/video/centered-splash.h',ROOT/'include/lib/video/font.h']},'ARM64':'pending Actions','hardware':'not tested'}
 if os.environ.get('GITHUB_ACTIONS')=='true':
  for name in ['validloader-service','validloader-kexec']:
   run(['aarch64-linux-gnu-gcc',*flags,'-static','-s','-march=armv8-a','-mbranch-protection=none',str(E/(name+'.c')),'-o',str(out/name)])
  result=run(['qemu-aarch64','-cpu','cortex-a53',str(out/'validloader-service'),'--self-test'],capture_output=True,text=True);(out/'arm64-self-test.txt').write_text(result.stdout)
  for name,src,extra in [('service',source,[]),('loader',fixture,['-Wno-builtin-declaration-mismatch','-idirafter',str(ROOT/'lib/unic')])]:
   executable=out/(name+'-sanitize');run(['cc',*flags,'-g','-fsanitize=address,undefined',*extra,str(src),'-o',str(executable)])
   args=[str(executable)]+(['--self-test']if name=='service'else[])
   result=run(args,capture_output=True,text=True);(out/(name+'-sanitized.txt')).write_text(result.stdout)
  proof['ARM64']='PASS userspace self-test on Cortex-A53 QEMU user';proof['ASan_UBSan']='PASS service and real bare renderer'
  proof['binaries']={n:sha(out/n) for n in ['validloader-service','validloader-kexec']}
 (out/'provenance.json').write_text(json.dumps(proof,indent=2)+'\n');print(json.dumps(proof))
if __name__=='__main__':main()
