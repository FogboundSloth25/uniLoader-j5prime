#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Execute the actual SMU configuration C with explicit MMIO mocks.

This checks requested permission bits/order, never hardware acceptance.
"""
from pathlib import Path
import argparse,hashlib,json,shutil,subprocess
sha=lambda b:hashlib.sha256(b).hexdigest()
def run(args,out):
 r=subprocess.run(args,capture_output=True,timeout=60);out.write_bytes(r.stdout+r.stderr);assert r.returncode==0,out.read_text();return r.stdout
p=argparse.ArgumentParser();p.add_argument('--source',required=True,type=Path);p.add_argument('--header',required=True,type=Path);p.add_argument('--out',required=True,type=Path);p.add_argument('--native-only',action='store_true');a=p.parse_args();out=a.out;out.mkdir(parents=True,exist_ok=True);text=a.source.read_text();start=text.index('static void dw_mci_exynos_config_smu(');end=text.index('\n}',start)+2;function=text[start:end];start=text.index('enum dw_mci_exynos_type {');end=text.index('\n};',start)+3;enum=text[start:end]
shutil.copyfile(a.header,out/'dw_mmc-exynos.h')
fixture='''#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define BIT(n) (1U << (n))
typedef uint32_t u32;
#include "dw_mmc-exynos.h"
'''+enum+'''
struct device_node { int on5xelte; };
struct device { struct device_node *of_node; };
struct dw_mci_exynos_priv_data { enum dw_mci_exynos_type ctrl_type; };
struct dw_mci { void *priv; struct device *dev; };
struct request { u32 reg, value; };
static struct request writes[3];
static unsigned int nwrites;
static int of_device_is_compatible(struct device_node *n, const char *compatible)
{
 assert(!strcmp(compatible,"samsung,exynos7570-dw-mshc-smu"));
 return n->on5xelte;
}
static void record(struct dw_mci *host, u32 reg, u32 value)
{
 assert(host && nwrites < 3);
 writes[nwrites++] = (struct request) {reg,value};
}
#define mci_writel(host, reg, value) record(host, SDMMC_##reg, value)
'''+function+'''
static void check(int target, enum dw_mci_exynos_type type, int expected, u32 permission)
{
 struct device_node node={target};
 struct device dev={&node};
 struct dw_mci_exynos_priv_data priv={type};
 struct dw_mci host={&priv,&dev};
 nwrites=0;
 dw_mci_exynos_config_smu(&host);
 assert(nwrites==(unsigned int)expected);
 if (expected) {
  assert(writes[0].reg==SDMMC_MPSBEGIN0 && writes[0].value==0);
  assert(writes[1].reg==SDMMC_MPSEND0 && writes[1].value==0xffffffffU);
  assert(writes[2].reg==SDMMC_MPSCTRL0 && writes[2].value==permission);
  assert((writes[2].value & SDMMC_MPSCTRL_NON_SECURE_WRITE_BIT)==(target ? 0 : SDMMC_MPSCTRL_NON_SECURE_WRITE_BIT));
 }
}
int main(void)
{
 check(1,DW_MCI_TYPE_EXYNOS7870_SMU,3,0x61);
 check(0,DW_MCI_TYPE_EXYNOS7870_SMU,3,0x71);
 check(0,DW_MCI_TYPE_EXYNOS5420_SMU,3,0x71);
 check(0,DW_MCI_TYPE_EXYNOS7_SMU,3,0x71);
 check(0,DW_MCI_TYPE_EXYNOS7870,0,0);
 check(1,DW_MCI_TYPE_EXYNOS7870,0,0);
 puts("STORAGE_SMU_TEST=PASS");
 return 0;
}
'''
source=out/'fixture.c';source.write_text(fixture);run(['gcc','-std=c11','-O2','-Wall','-Wextra','-Werror',str(source),'-o',str(out/'native')],out/'native-build.txt');assert b'STORAGE_SMU_TEST=PASS' in run([str((out/'native').resolve())],out/'native.txt');run(['gcc','-std=c11','-O1','-g','-fsanitize=address,undefined','-fno-omit-frame-pointer',str(source),'-o',str(out/'sanitized')],out/'sanitized-build.txt');assert b'STORAGE_SMU_TEST=PASS' in run([str((out/'sanitized').resolve())],out/'sanitized.txt')
arm='not run: native-only'
if not a.native_only:
 run(['aarch64-linux-gnu-gcc','-std=c11','-static','-O2','-Wall','-Wextra','-Werror',str(source),'-o',str(out/'arm64')],out/'arm64-build.txt');assert b'STORAGE_SMU_TEST=PASS' in run(['qemu-aarch64','-cpu','cortex-a53',str(out/'arm64')],out/'arm64.txt');arm='PASS'
r={'result':'PASS','source_sha256':sha(a.source.read_bytes()),'header_sha256':sha(a.header.read_bytes()),'function_sha256':sha(function.encode()),'runner_sha256':sha(Path(__file__).read_bytes()),'ARM64':arm,'ASan_UBSan':'PASS','permission7570':'0x61: secure-write/nonsecure-read/valid; nonsecure-write omitted','other_Exynos_SMU':'existing0x71 unchanged','boundary':'Actual function with MMIO/OF mocks. Requested bits/order only; no hardware permission or storage read acceptance.'};(out/'provenance.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r))
