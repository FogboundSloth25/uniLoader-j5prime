#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the actual7570 timer setter and extended getter with MMIO mocks.

The independent oracle checks representable waits, saturation, extension field,
rounding and the observed clock-dependent regression. No hardware emulation.
"""
from pathlib import Path
import argparse,hashlib,json,re,subprocess
p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--core-source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--native-only',action='store_true');a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True);text=a.source.read_text()
def fn(name):
 m=re.search(r'static (?:void|u32) '+name+r'\(',text);assert m,name;return text[m.start():text.index('\n}',m.start())+2]
setter=fn('dw_mci_exynos7570_set_data_timeout');getter=fn('dw_mci_exynos_get_drto_clks')
wire_getter=fn('dw_mci_exynos7570_get_drto_clks')
core=a.core_source.read_text();start=core.index('static void dw_mci_set_drto(');watchdog=core[start:core.index('\n}',start)+2]
start=text.index('static const struct dw_mci_drv_data exynos7570_drv_data = {');row=text[start:text.index('\n};',start)]
assert re.search(r'\.set_data_timeout\s*=\s*dw_mci_exynos7570_set_data_timeout',row)
assert re.search(r'\.get_drto_clks\s*=\s*dw_mci_exynos7570_get_drto_clks',row)
assert text.count('.set_data_timeout\t= dw_mci_exynos7570_set_data_timeout')==1
assert re.search(r'if \(priv->ctrl_type == DW_MCI_TYPE_ARTPEC8 \|\|\s+of_device_is_compatible\(host->dev->of_node,\s+"samsung,exynos7570-dw-mshc-smu"\)\) \{\s+/\*[^*]+\*/\s+host->quirks \|= DW_MMC_QUIRK_EXTENDED_TMOUT;',text)
c=r'''#include <assert.h>
#include <stdint.h>
#include <stdio.h>
typedef uint32_t u32;
typedef uint64_t u64;
#define BIT(x) (1U<<(x))
#define NSEC_PER_SEC 1000000000ULL
#define DIV_ROUND_UP_ULL(n,d) (((n)+(d)-1)/(d))
struct mmc_data { unsigned blksz,blocks; };
struct mmc_host { struct { unsigned bus_width; } ios; };
struct dw_mci;
struct dw_mci_drv_data { u32 (*get_drto_clks)(struct dw_mci *); };
struct dw_mci { unsigned long bus_hz; u32 clkdiv,tmout; unsigned writes;
 struct mmc_data *data; struct mmc_host *mmc;
 const struct dw_mci_drv_data *drv_data; unsigned armed_ms; int irq_lock; };
#define MMC_BUS_WIDTH_4 2
#define MMC_BUS_WIDTH_8 3
#define MSEC_PER_SEC 1000ULL
#define dev_dbg(...) ((void)0)
#define spin_lock_irqsave(lock,flags) do { (void)(lock);(flags)=0; } while(0)
#define spin_unlock_irqrestore(lock,flags) do { (void)(lock);(void)(flags); } while(0)
#define EVENT_DATA_COMPLETE 1
#define STATE_SENDING_DATA 2
#define STATE_DATA_BUSY 3
#define DW_MCI_WD_DATA_EVENTS BIT(2)
static void dw_mci_wd_arm(struct dw_mci *h,unsigned ms,unsigned long a,
 unsigned long b,unsigned long c) { h->armed_ms=ms;(void)a;(void)b;(void)c; }
#define mci_readl(h,r) ((h)->r)
#define mci_writel(h,r,v) do { (h)->r=(v);(h)->writes++; } while(0)
#define CLKDIV clkdiv
#define TMOUT tmout
'''+setter+'\n'+getter+'\n'+wire_getter+'\n'+watchdog+r'''
static unsigned tests;
static void check(unsigned hz,unsigned div,unsigned ns) {
 struct dw_mci h={.bus_hz=hz,.clkdiv=div};
 unsigned divisor=(div&255)*2;if(!divisor)divisor=1;
 /* Independent single fraction, in contrast to the setter's two steps. */
 uint64_t den=1000000000ULL*divisor;
 uint64_t need=((uint64_t)ns*hz+den-1)/den;
 dw_mci_exynos7570_set_data_timeout(&h,ns);
 assert(h.writes==1 && (h.tmout&255)==255);
 unsigned ext=(h.tmout>>8)&7;
 unsigned ticks=dw_mci_exynos_get_drto_clks(&h);
 if(!need || need>0xfffff8) {
  assert(h.tmout==0xffffffffU && ext==7 && ticks==0x6fffff2);
 } else {
  assert(ext==1 && ticks>=need && ticks-need<=7);
  assert(ticks==((h.tmout>>11)*8));
 }
 tests++;
}
static void wire_check(unsigned hz,unsigned div,unsigned bits,unsigned blocks) {
 struct mmc_data data={512,blocks};struct mmc_host mmc={.ios={bits}};
 struct dw_mci h={.bus_hz=hz,.clkdiv=div,.data=&data,.mmc=&mmc};
 const struct dw_mci_drv_data old_ops={dw_mci_exynos_get_drto_clks};
 const struct dw_mci_drv_data new_ops={dw_mci_exynos7570_get_drto_clks};
 unsigned divisor=(div&255)*2;if(!divisor)divisor=1;
 unsigned width=bits==3?8:bits==2?4:1;
 uint64_t wire=(4096/width+18ULL)*blocks;
 dw_mci_exynos7570_set_data_timeout(&h,150000000);
 uint64_t base=dw_mci_exynos_get_drto_clks(&h);
 h.drv_data=&old_ops;dw_mci_set_drto(&h);unsigned old_ms=h.armed_ms;
 h.drv_data=&new_ops;dw_mci_set_drto(&h);
 uint64_t expected=((base+wire)*divisor*1000+hz-1)/hz+10;
 assert(h.armed_ms==expected && h.armed_ms>=old_ms);
 if(hz==43671875 && div==3 && bits==0 && blocks==1024) {
  unsigned wire_ms=(wire*divisor*1000+hz-1)/hz;
  assert(old_ms<wire_ms && h.armed_ms>wire_ms+150);
 }
 h.data=0;assert(dw_mci_exynos7570_get_drto_clks(&h)==base);
 tests++;
}
int main(void) {
 static const unsigned hz[]={43671875,174687500,700000000};
 static const unsigned div[]={0,1,2,3,6,22,55,255};
 static const unsigned ns[]={0,1,100,1000,150000000,150000100,200000000,1000000000,0xffffffffU};
 for(unsigned i=0;i<sizeof(hz)/sizeof(*hz);i++)
  for(unsigned j=0;j<sizeof(div)/sizeof(*div);j++)
   for(unsigned k=0;k<sizeof(ns)/sizeof(*ns);k++)check(hz[i],div[j],ns[k]);
 uint32_t seed=7570;
 for(unsigned i=0;i<4096;i++) { seed=seed*1664525U+1013904223U;check(hz[i%3],div[i%8],seed); }
 struct dw_mci h={.bus_hz=43671875,.clkdiv=2};
 dw_mci_exynos7570_set_data_timeout(&h,150000000);
 assert(((1637696U>>0)&7)==0); /* Generic encoding's invalid extension. */
 assert(((h.tmout>>8)&7)==1 && dw_mci_exynos_get_drto_clks(&h)==1637696U);
 for(unsigned i=0;i<sizeof(hz)/sizeof(*hz);i++)
  for(unsigned j=0;j<sizeof(div)/sizeof(*div);j++)
   for(unsigned k=0;k<3;k++)
    for(unsigned n=0;n<5;n++) {static const unsigned width[]={0,2,3};static const unsigned blocks[]={0,1,8,256,1024};wire_check(hz[i],div[j],width[k],blocks[n]);}
 printf("STORAGE_TIMEOUT_TEST=PASS cases=%u regression=extension0_to1\\n",tests);
 return 0;
}
'''
f=a.out/'fixture.c';f.write_text(c)
def run(cmd,label):
 z=subprocess.run(cmd,capture_output=True,timeout=60);(a.out/(label+'.txt')).write_bytes(z.stdout+z.stderr);assert z.returncode==0,(label,(z.stdout+z.stderr).decode());return z.stdout
run(['gcc','-std=c11','-O2','-Wall','-Wextra','-Werror',str(f),'-o',str(a.out/'native')],'native-build');assert b'STORAGE_TIMEOUT_TEST=PASS' in run([str((a.out/'native').resolve())],'native')
arm=san='not run: local native-only'
if not a.native_only:
 run(['gcc','-std=c11','-O1','-g','-fsanitize=address,undefined','-fno-omit-frame-pointer',str(f),'-o',str(a.out/'sanitized')],'sanitized-build');assert b'STORAGE_TIMEOUT_TEST=PASS' in run([str((a.out/'sanitized').resolve())],'sanitized');san='PASS'
 run(['aarch64-linux-gnu-gcc','-std=c11','-static','-O2','-Wall','-Wextra','-Werror',str(f),'-o',str(a.out/'arm64')],'arm64-build');assert b'STORAGE_TIMEOUT_TEST=PASS' in run(['qemu-aarch64','-cpu','cortex-a53',str(a.out/'arm64')],'arm64');arm='PASS'
sha=lambda b:hashlib.sha256(b).hexdigest()
v={'result':'PASS','source_sha256':sha(a.source.read_bytes()),'setter_sha256':sha(setter.encode()),'getter_sha256':sha(getter.encode()),'fixture_sha256':sha(c.encode()),'runner_sha256':sha(Path(__file__).read_bytes()),'native_cases':4672,'wire_time_watchdog':'Actual common dw_mci_set_drto plus7570 getter; payload/framing and decoded card wait; large-transfer regression PASS','core_sha256':sha(a.core_source.read_bytes()),'wire_getter_sha256':sha(wire_getter.encode()),'watchdog_sha256':sha(watchdog.encode()),'ARM64':arm,'ASan_UBSan':san,'7570_callbacks_and_error_quirk':'PASS source gate','other_Exynos':'No callback changes; ARTPEC8 existing path retained','boundary':'Actual C with explicit register mocks; physical boot/default block-read acceptance pending'};(a.out/'provenance.json').write_text(json.dumps(v,indent=2)+'\n');print(json.dumps(v))
