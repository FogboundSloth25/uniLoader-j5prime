#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the actual7570 timer setter and extended getter with MMIO mocks.

The independent oracle checks representable waits, saturation, extension field,
rounding and the observed clock-dependent regression. No hardware emulation.
"""
from pathlib import Path
import argparse,hashlib,json,re,subprocess
p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--native-only',action='store_true');a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True);text=a.source.read_text()
def fn(name):
 m=re.search(r'static (?:void|u32) '+name+r'\(',text);assert m,name;return text[m.start():text.index('\n}',m.start())+2]
setter=fn('dw_mci_exynos7570_set_data_timeout');getter=fn('dw_mci_exynos_get_drto_clks')
start=text.index('static const struct dw_mci_drv_data exynos7570_drv_data = {');row=text[start:text.index('\n};',start)]
assert re.search(r'\.set_data_timeout\s*=\s*dw_mci_exynos7570_set_data_timeout',row)
assert re.search(r'\.get_drto_clks\s*=\s*dw_mci_exynos_get_drto_clks',row)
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
struct dw_mci { unsigned long bus_hz; u32 clkdiv,tmout; unsigned writes; };
#define mci_readl(h,r) ((h)->r)
#define mci_writel(h,r,v) do { (h)->r=(v);(h)->writes++; } while(0)
#define CLKDIV clkdiv
#define TMOUT tmout
'''+setter+'\n'+getter+r'''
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
v={'result':'PASS','source_sha256':sha(a.source.read_bytes()),'setter_sha256':sha(setter.encode()),'getter_sha256':sha(getter.encode()),'fixture_sha256':sha(c.encode()),'runner_sha256':sha(Path(__file__).read_bytes()),'native_cases':4312,'ARM64':arm,'ASan_UBSan':san,'7570_callbacks_and_error_quirk':'PASS source gate','other_Exynos':'No callback changes; ARTPEC8 existing path retained','boundary':'Actual C with explicit register mocks; physical boot/default block-read acceptance pending'};(a.out/'provenance.json').write_text(json.dumps(v,indent=2)+'\n');print(json.dumps(v))
