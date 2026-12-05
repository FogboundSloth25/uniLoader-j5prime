#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actual7570 HS200 policy/tuning C with OF, clock and MMIO mocks.

Not an Exynos controller/signal model. ARM64 execution is CI-only.
"""
from pathlib import Path
import argparse,hashlib,json,re,subprocess
p=argparse.ArgumentParser();p.add_argument('--source',required=True,type=Path);p.add_argument('--header',required=True,type=Path);p.add_argument('--out',required=True,type=Path);p.add_argument('--native-only',action='store_true');a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True);s=a.source.read_text()
def fn(name):
 m=re.search(r'static (?:inline )?(?:void|int|u8|s8) '+name+r'\(',s);assert m,name;return s[m.start():s.index('\n}',m.start())+2]
def block(start):
 i=s.index(start);return s[i:s.index('\n};',i)+3]
enum=block('enum dw_mci_exynos_type {');priv=block('struct dw_mci_exynos_priv_data {')
names=['dw_mci_exynos_set_ios','dw_mci_exynos7570_set_ios','dw_mci_exynos7570_parse_hs200','dw_mci_exynos_get_clksmpl','dw_mci_exynos_set_clksmpl','dw_mci_exynos_move_next_clksmpl','dw_mci_exynos_get_best_clksmpl','dw_mci_exynos_execute_tuning','dw_mci_exynos7570_execute_tuning'];functions={n:fn(n) for n in names}
row=block('static const struct dw_mci_drv_data exynos7570_drv_data = {')
for name in ['set_ios','execute_tuning']:
 assert re.search(r'\.'+name+r'\s*=\s*dw_mci_exynos7570_'+name+r'\s*,',row)
assert '.prepare_hs400_tuning' not in row
parse=fn('dw_mci_exynos_parse_dt');assert parse.index('dw_mci_exynos7570_parse_hs200(np, priv, div)')<parse.index('host->priv = priv;')
(a.out/'dw_mmc-exynos.h').write_bytes(a.header.read_bytes())
c=r'''#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <errno.h>
#include <string.h>
typedef uint8_t u8; typedef int8_t s8; typedef uint32_t u32;
#define BIT(n) (1U<<(n))
#include "dw_mmc-exynos.h"
#define MMC_BUS_WIDTH_8 3
#define MMC_TIMING_MMC_HS200 9
#define MMC_TIMING_MMC_HS400 10
#define MMC_TIMING_MMC_DDR52 8
#define MMC_TIMING_UHS_SDR104 6
#define MMC_TIMING_UHS_SDR50 5
#define MMC_TIMING_UHS_DDR50 7
#define MMC_SEND_TUNING_BLOCK_HS200 21
'''+enum+'\n'+priv+r'''
struct device_node { bool target,cap; int error; u32 sample,drive; };
struct device { int unused; };
struct mmc_host { struct device class_dev; };
struct dw_mci { void *priv; struct device *dev; struct mmc_host *mmc; unsigned long bus_hz; };
struct mmc_ios { unsigned clock,timing,bus_width; };
/* Symbolic fake register indices, not physical MMIO addresses. */
enum { CLKSEL, CLKSEL64, CLKDIV, TMOUT };
static u32 regs[4];static unsigned layout,mask,reads,tmout_writes,warnings,infos;
static unsigned configured,wanted,clock_calls,errors,tests;
#define mci_readl(h,r) regs[r]
static void write_reg(unsigned r,u32 v){regs[r]=v;if(r==TMOUT){assert(v==UINT32_MAX);tmout_writes++;}}
#define mci_writel(h,r,v) write_reg(r,v)
#define dev_warn(...) (++warnings)
#define dev_info(...) (++infos)
#define dev_err(...) (++errors)
static bool of_device_is_compatible(struct device_node *n,const char *v){assert(!strcmp(v,"samsung,exynos7570-dw-mshc-smu"));return n->target;}
static bool of_property_read_bool(struct device_node *n,const char *v){assert(!strcmp(v,"mmc-hs200-1_8v"));return n->cap;}
static int of_property_read_u32_array(struct device_node *n,const char *v,u32 *t,unsigned count){assert(!strcmp(v,"samsung,dw-mshc-hs200-timing")&&count==2);if(n->error)return n->error;t[0]=n->sample;t[1]=n->drive;return 0;}
static u8 ror8(u8 x,unsigned n){n&=7;return n?(u8)((x>>n)|(x<<(8-n))):x;}
static int mmc_send_tuning(struct mmc_host *m,u32 op,void *x){(void)m;(void)x;assert(op==21);reads++;return mask&(1U<<(regs[layout]&7))?0:-EIO;}
static void dw_mci_exynos_set_clksel_timing(struct dw_mci *h,u32 x){(void)h;regs[layout]=(regs[layout]&~SDMMC_CLKSEL_TIMING_MASK)|x;}
static void dw_mci_exynos_config_hs400(struct dw_mci *h,u32 x){(void)h;configured=x;}
static void dw_mci_exynos_adjust_clock(struct dw_mci *h,unsigned x){(void)h;wanted=x;clock_calls++;}
'''+ '\n\n'.join(functions.values())+r'''
static void parse_cases(void){
 struct dw_mci_exynos_priv_data p={0};struct device_node n={.target=true,.cap=true,.sample=0,.drive=3};
 assert(dw_mci_exynos7570_parse_hs200(&n,&p,3)==0&&p.hs200_enabled&&p.hs200_timing==0x03030000&&p.tuned_sample==0);tests++;
 for(unsigned x=0;x<8;x++)for(unsigned y=0;y<8;y++){
  memset(&p,0,sizeof(p));n.sample=x;n.drive=y;assert(!dw_mci_exynos7570_parse_hs200(&n,&p,3));assert(p.hs200_enabled&&(p.hs200_timing&7)==x&&((p.hs200_timing>>16)&7)==y&&p.tuned_sample==x);tests++;
 }
 for(unsigned x=0;x<8;x++)if(x!=3){memset(&p,0,sizeof(p));assert(dw_mci_exynos7570_parse_hs200(&n,&p,x)==-EINVAL&&!p.hs200_enabled);tests++;}
 n.sample=8;n.drive=3;memset(&p,0,sizeof(p));assert(dw_mci_exynos7570_parse_hs200(&n,&p,3)==-EINVAL&&!p.hs200_enabled);tests++;
 n.sample=0;n.drive=8;assert(dw_mci_exynos7570_parse_hs200(&n,&p,3)==-EINVAL&&!p.hs200_enabled);tests++;
 for(unsigned i=0;i<3;i++){static const int errs[]={-EINVAL,-ENODATA,-EOVERFLOW};n.error=errs[i];assert(dw_mci_exynos7570_parse_hs200(&n,&p,3)==errs[i]&&!p.hs200_enabled);tests++;}
 n.cap=false;assert(!dw_mci_exynos7570_parse_hs200(&n,&p,3)&&!p.hs200_enabled);tests++;
 n.cap=true;n.target=false;assert(!dw_mci_exynos7570_parse_hs200(&n,&p,3)&&!p.hs200_enabled);tests++;
}
static void policy_cases(void){
 struct dw_mci_exynos_priv_data p={.ctrl_type=DW_MCI_TYPE_EXYNOS7870_SMU,.hs200_enabled=true,.sdr_timing=0x03020000,.ddr_timing=0x03040002,.hs400_timing=0x01040000,.hs200_timing=0x03030000,.ciu_div=3};struct dw_mci h={.priv=&p};struct mmc_ios ios={.clock=200000000,.timing=9,.bus_width=3};layout=CLKSEL64;
 for(unsigned sample=0;sample<8;sample++)for(unsigned before=0;before<8;before++){
  p.tuned_sample=sample;u32 original=0xc8a85b40|before;regs[CLKSEL64]=original;clock_calls=0;
  dw_mci_exynos7570_set_ios(&h,&ios);
  assert(regs[CLKSEL64]==((original&~(SDMMC_CLKSEL_TIMING_MASK|BIT(30)|BIT(19)|BIT(23)|BIT(22)|BIT(6)))|0x03030000|sample));
  assert((regs[CLKSEL64] & (3U<<22))==0);
  assert(wanted==200000000&&clock_calls==1&&configured==9&&p.tuned_sample==sample);tests++;
  /* A subsequent call must retain the selected sample and every other bit. */
  u32 saved=regs[CLKSEL64];dw_mci_exynos7570_set_ios(&h,&ios);assert(regs[CLKSEL64]==saved);tests++;
 }
 for(unsigned timing=0;timing<11;timing++)if(timing!=9){
  ios.timing=timing;regs[CLKSEL64]=0xc8a85b46;dw_mci_exynos_set_ios(&h,&ios);u32 expected=regs[CLKSEL64];unsigned rate=wanted;
  regs[CLKSEL64]=0xc8a85b46;dw_mci_exynos7570_set_ios(&h,&ios);assert(regs[CLKSEL64]==expected&&wanted==rate);tests++;
 }
 p.hs200_enabled=false;ios.timing=9;regs[CLKSEL64]=0x12345678;clock_calls=errors=0;dw_mci_exynos7570_set_ios(&h,&ios);assert(regs[CLKSEL64]==0x12345678&&clock_calls==0&&errors==1);tests++;
}
static void tuning_cases(void){
 for(unsigned wide=0;wide<2;wide++)for(unsigned m=0;m<256;m++)for(unsigned start=0;start<8;start++){
  struct dw_mci_exynos_priv_data p={.ctrl_type=wide?DW_MCI_TYPE_EXYNOS7870_SMU:DW_MCI_TYPE_EXYNOS5250,.tuned_sample=7,.hs200_enabled=true,.hs200_timing=0x03030000};struct mmc_host mmc={0};struct dw_mci h={.priv=&p,.mmc=&mmc};
  layout=wide?CLKSEL64:CLKSEL;regs[layout]=0x03030000|start;u32 non_sample=regs[layout]&~7U;mask=m;reads=tmout_writes=warnings=infos=0;
  int ret=wide?dw_mci_exynos7570_execute_tuning(&h,21):dw_mci_exynos_execute_tuning(&h,21);
  assert(reads==8&&tmout_writes==8&&p.tuning_candidates==m&&infos==wide);
  assert((regs[layout]&~7U)==non_sample);
  if(!m){assert(ret==-EIO&&warnings==1&&p.tuned_sample==7);}else{
   assert(ret==0&&!warnings&&p.tuned_sample<8&&(m&(1U<<p.tuned_sample))&&(regs[layout]&7)==p.tuned_sample);
   if(wide){struct mmc_ios ios={.clock=200000000,.timing=9,.bus_width=3};u32 selected=p.tuned_sample;dw_mci_exynos7570_set_ios(&h,&ios);assert((regs[layout]&7)==selected);}
  }tests++;
 }
 struct dw_mci_exynos_priv_data p={0};struct dw_mci h={.priv=&p};reads=0;assert(dw_mci_exynos7570_execute_tuning(&h,21)==-EINVAL&&!reads);p.hs200_enabled=true;assert(dw_mci_exynos7570_execute_tuning(&h,19)==-EINVAL&&!reads);tests+=2;
}
int main(void){parse_cases();policy_cases();tuning_cases();printf("STORAGE_HS200_TEST=PASS cases=%u\n",tests);return 0;}
'''
f=a.out/'fixture.c';f.write_text(c)
def run(cmd,label):
 z=subprocess.run(cmd,capture_output=True,timeout=60);(a.out/(label+'.txt')).write_bytes(z.stdout+z.stderr);assert z.returncode==0,(label,(z.stdout+z.stderr).decode());return z.stdout
run(['gcc','-std=c11','-O2','-Wall','-Wextra','-Werror',str(f),'-o',str(a.out/'native')],'native-build');native=run([str((a.out/'native').resolve())],'native');assert b'STORAGE_HS200_TEST=PASS' in native
arm=san='not run: local native-only'
if not a.native_only:
 run(['gcc','-std=c11','-O1','-g','-fsanitize=address,undefined','-fno-omit-frame-pointer',str(f),'-o',str(a.out/'sanitized')],'sanitized-build');assert b'STORAGE_HS200_TEST=PASS' in run([str((a.out/'sanitized').resolve())],'sanitized');san='PASS'
 run(['aarch64-linux-gnu-gcc','-std=c11','-static','-O2','-Wall','-Wextra','-Werror',str(f),'-o',str(a.out/'arm64')],'arm64-build');assert b'STORAGE_HS200_TEST=PASS' in run(['qemu-aarch64','-cpu','cortex-a53',str(a.out/'arm64')],'arm64');arm='PASS'
sha=lambda b:hashlib.sha256(b).hexdigest()
r={'result':'PASS','source_sha256':sha(a.source.read_bytes()),'header_sha256':sha(a.header.read_bytes()),'runner_sha256':sha(Path(__file__).read_bytes()),'fixture_sha256':sha(c.encode()),'functions':{k:sha(v.encode()) for k,v in functions.items()},'native_result':native.decode().strip(),'ARM64':arm,'ASan_UBSan':san,'failure_controls':['missing/malformed/out-of-range timing','wrong divider','disabled capability/non7570','empty CMD21 mask-EIO','wrong opcode','phase retention after set_ios'],'unchanged_modes':'non-HS2007570 policy matches actual generic set_ios; generic tuning also covered','boundary':'Actual policy/algorithm C with explicit OF/MMIO/clock/command mocks; not signal/voltage/hardware emulation and no physical HS200 acceptance'}
(a.out/'provenance.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r))
