#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the actual retained-initrd DT/range validator against a real board DT."""
from pathlib import Path
import argparse,subprocess,json
root=Path(__file__).resolve().parents[2]
p=argparse.ArgumentParser();p.add_argument('--dtb',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();out=a.out.resolve();out.mkdir(parents=True,exist_ok=True)
source=out/'layout-fixture.c'
source.write_text(r'''#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CONFIG_PAYLOAD_ENTRY 0x50000000UL
#define CONFIG_FDT_BUF_SIZE 65536
#define VALIDLOADER_SCRATCH_START 0x489fe000UL
#define VALIDLOADER_SCRATCH_BYTES 0x11000UL
#define VALIDLOADER_STACK_START 0x48a10000UL
#include <main/initrd-layout.h>
static int check(void *dt,void *image,uint64_t image_bytes,uint64_t a,uint64_t n) {
 int chosen=fdt_path_offset(dt,"/chosen");assert(chosen>=0);
 assert(!fdt_setprop_u64(dt,chosen,"linux,initrd-start",a));
 assert(!fdt_setprop_u64(dt,chosen,"linux,initrd-end",a+n));
 return retained_initrd_safe(dt,image,image_bytes,a,n);
}
int main(int argc,char **argv) {
 assert(argc==2);FILE *f=fopen(argv[1],"rb");assert(f);unsigned char dt[65536];size_t got=fread(dt,1,sizeof(dt),f);assert(got>64 && !ferror(f));fclose(f);assert(!fdt_open_into(dt,dt,sizeof(dt)));
 unsigned char image[64]={0};image[56]='A';image[57]='R';image[58]='M';image[59]=0x64;image[18]=0x7d;
 assert(check(dt,image,sizeof(image),0x40776000,0x1286bee));
 assert(check(dt,image,sizeof(image),0x47776000,0x1286bee));
 assert(!check(dt,image,sizeof(image),0x50000000,4096));
 assert(!check(dt,image,sizeof(image),0x507cf000,8192));
 assert(!check(dt,image,sizeof(image),0x52800000,4096));
 assert(!check(dt,image,sizeof(image),0x7e700000,4096));
 assert(!check(dt,image,sizeof(image),0x489fe000,4096));
 assert(!check(dt,image,sizeof(image),0x48a10000,4096));
 assert(!check(dt,image,sizeof(image),0x3ffff000,4096));
 assert(!check(dt,image,sizeof(image),0xc0000000,4096));
 assert(!check(dt,image,sizeof(image),0x40776001,4096));
 assert(!check(dt,image,sizeof(image),0x40776000,0));
 assert(!check(dt,image,sizeof(image),0xfffffffffffff000ULL,8192));
 assert(!check(dt,image,sizeof(image),0x40776000,~0ULL));
 image[56]=0;assert(!check(dt,image,sizeof(image),0x40776000,4096));image[56]='A';
 assert(!check(dt,image,63,0x40776000,4096));
 int chosen=fdt_path_offset(dt,"/chosen");assert(!fdt_setprop_u64(dt,chosen,"linux,initrd-start",0x42000000));
 assert(!retained_initrd_safe(dt,image,sizeof(image),0x40776000,4096));
 int mem=fdt_node_offset_by_prop_value(dt,-1,"device_type","memory",7);assert(mem>=0);
 assert(!fdt_setprop(dt,mem,"reg","bad",3));assert(!check(dt,image,sizeof(image),0x40776000,4096));
 puts("RETAINED_INITRD_LAYOUT_PASS positive/unaligned/overflow/DRAM/reservations/Image-memory/scratch/stack/bad-DT");return 0;
}
''')
files=[root/'lib/libfdt'/n for n in ['fdt.c','fdt_ro.c','fdt_rw.c','fdt_wip.c','fdt_strerror.c']]
env=out/'host-libfdt-env.h';text=(root/'include/lib/libfdt/libfdt_env.h').read_text();text=text.replace('#define INT32_MAX\tS32_MAX','#ifndef INT32_MAX\n#define INT32_MAX S32_MAX\n#endif').replace('#define INT_MAX\t\t((int)(~0U >> 1))','#ifndef INT_MAX\n#define INT_MAX ((int)(~0U >> 1))\n#endif');env.write_text(text)
cmd=['cc','-D_GNU_SOURCE','-include',str(env),'-I'+str(root/'include/lib/libfdt'),'-std=c11','-O2','-Wall','-Wextra','-Werror','-Wno-sign-compare','-Wno-unused-parameter','-D__optimized_memcpy=memcpy','-D__optimized_memmove=memmove','-I'+str(root/'include'),str(source),*[str(f)for f in files],'-o',str(out/'layout-fixture')]
subprocess.run(cmd,check=True);run=subprocess.run([str(out/'layout-fixture'),str(a.dtb.resolve())],check=True,capture_output=True,text=True);(out/'result.json').write_text(json.dumps({'result':'PASS','actual_C_validator':'PASS','cases':18,'output':run.stdout},indent=2)+'\n');print(run.stdout,end='')
