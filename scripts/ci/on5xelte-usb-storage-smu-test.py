#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Execute actual SMU/FMP setup C with explicit firmware and MMIO mocks.

The fixture checks ABI words, ordering and failures, not secure firmware,
SMU enforcement, real DMA or physical storage acceptance.
"""
from pathlib import Path
import argparse, hashlib, json, re, shutil, subprocess

sha = lambda b: hashlib.sha256(b).hexdigest()

def run(args, out):
    r = subprocess.run(args, capture_output=True, timeout=60)
    out.write_bytes(r.stdout + r.stderr)
    assert r.returncode == 0, out.read_text()
    return r.stdout

p = argparse.ArgumentParser()
p.add_argument('--source', required=True, type=Path)
p.add_argument('--header', required=True, type=Path)
p.add_argument('--binding', required=True, type=Path)
p.add_argument('--out', required=True, type=Path)
p.add_argument('--native-only', action='store_true')
a = p.parse_args()
out = a.out
out.mkdir(parents=True, exist_ok=True)
binding = a.binding.read_text()
assert ('      - items:\n          - const: samsung,exynos7570-dw-mshc-smu\n'
        '          - const: samsung,exynos7870-dw-mshc-smu') in binding, 'Missing7570 binding in actual patched tree'
text = a.source.read_text()
start = text.index('static int dw_mci_exynos_config_smu(')
end = text.index('\n}', start) + 2
function = text[start:end]
start = text.index('enum dw_mci_exynos_type {')
end = text.index('\n};', start) + 3
enum = text[start:end]
constants = '\n'.join(re.findall(r'^#define EXYNOS7570_.*$', text, re.M))
assert len(constants.splitlines()) == 4
shutil.copyfile(a.header, out / 'dw_mmc-exynos.h')
fixture = r'''#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define BIT(n) (1U << (n))
typedef uint32_t u32;
#include "dw_mmc-exynos.h"
''' + enum + '\n' + constants + r'''
struct device_node { int on5xelte; };
struct device { struct device_node *of_node; };
struct dw_mci_exynos_priv_data { enum dw_mci_exynos_type ctrl_type; };
struct dw_mci { void *priv; struct device *dev; };
struct arm_smccc_res { unsigned long a0, a1, a2, a3; };
struct request { u32 reg, value; };
static struct request writes[3];
static unsigned int nwrites, nreads, smc_calls;
static unsigned long firmware_result;
static bool bad_readback;
static int of_device_is_compatible(struct device_node *n, const char *compatible)
{
 assert(!strcmp(compatible, "samsung,exynos7570-dw-mshc-smu"));
 return n->on5xelte;
}
static void arm_smccc_smc(unsigned long a0, unsigned long a1,
 unsigned long a2, unsigned long a3, unsigned long a4, unsigned long a5,
 unsigned long a6, unsigned long a7, struct arm_smccc_res *res)
{
 assert(nwrites == 0 && nreads == 0 && smc_calls == 0);
 /* Exact OEM include/linux/smc.h ABI; never a key operation. */
 assert(a0 == 0xc2001810UL && a1 == 8 && a2 == 0x13541000UL);
 assert(a3 == 0 && a4 == 0 && a5 == 0 && a6 == 0 && a7 == 0);
 smc_calls++;
 res->a0 = firmware_result;
}
static void dev_err(struct device *dev, const char *fmt, ...)
{
 assert(dev && fmt);
}
static void dev_info(struct device *dev, const char *fmt, ...)
{
 assert(dev && fmt);
}
static void record(struct dw_mci *host, u32 reg, u32 value)
{
 assert(host && nwrites < 3);
 if (host->dev->of_node->on5xelte)
  assert(smc_calls == 1 && firmware_result == 0);
 writes[nwrites++] = (struct request){reg, value};
}
static u32 read_reg(struct dw_mci *host, u32 reg)
{
 assert(host && smc_calls == 1 && firmware_result == 0 && nwrites == 3);
 nreads++;
 if (reg == SDMMC_MPSCTRL0)
  return writes[2].value ^ (bad_readback ? 0x10 : 0);
 assert(reg == SDMMC_MPSECURITY);
 return 0x12345678; /* Explicit mock, never a hardware interpretation. */
}
#define mci_writel(host, reg, value) record(host, SDMMC_##reg, value)
#define mci_readl(host, reg) read_reg(host, SDMMC_##reg)
''' + function + r'''
static void check(int target, enum dw_mci_exynos_type type,
 unsigned long smc_result, bool corrupt, int expected_error,
 unsigned int expected_writes, unsigned int expected_smc, u32 permission)
{
 struct device_node node = {target};
 struct device dev = {&node};
 struct dw_mci_exynos_priv_data priv = {type};
 struct dw_mci host = {&priv, &dev};
 nwrites = nreads = smc_calls = 0;
 firmware_result = smc_result;
 bad_readback = corrupt;
 assert(dw_mci_exynos_config_smu(&host) == expected_error);
 assert(nwrites == expected_writes && smc_calls == expected_smc);
 assert(nreads == (target && expected_writes ? 2U : 0U));
 if (expected_writes) {
  assert(writes[0].reg == SDMMC_MPSBEGIN0 && writes[0].value == 0);
  assert(writes[1].reg == SDMMC_MPSEND0 && writes[1].value == 0xffffffffU);
  assert(writes[2].reg == SDMMC_MPSCTRL0 && writes[2].value == permission);
 }
}
int main(void)
{
 check(1, DW_MCI_TYPE_EXYNOS7870_SMU, 0, false, 0, 3, 1, 0xf1);
 check(0, DW_MCI_TYPE_EXYNOS7870_SMU, 7, false, 0, 3, 0, 0x71);
 check(0, DW_MCI_TYPE_EXYNOS5420_SMU, 0, false, 0, 3, 0, 0x71);
 check(0, DW_MCI_TYPE_EXYNOS7_SMU, 0, false, 0, 3, 0, 0x71);
 check(0, DW_MCI_TYPE_EXYNOS7870, 0, false, 0, 0, 0, 0);
 check(1, DW_MCI_TYPE_EXYNOS7870, 0, false, -EINVAL, 0, 0, 0);
 check(1, DW_MCI_TYPE_EXYNOS7870_SMU, ~0UL, false, -EIO, 0, 1, 0);
 check(1, DW_MCI_TYPE_EXYNOS7870_SMU, 5, false, -EIO, 0, 1, 0);
 check(1, DW_MCI_TYPE_EXYNOS7870_SMU, 0, true, -EIO, 3, 1, 0xf1);
 puts("STORAGE_SMU_TEST=PASS");
 return 0;
}
'''
source = out / 'fixture.c'
source.write_text(fixture)
run(['gcc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(out / 'native')], out / 'native-build.txt')
assert b'STORAGE_SMU_TEST=PASS' in run([str((out / 'native').resolve())], out / 'native.txt')
run(['gcc', '-std=c11', '-O1', '-g', '-fsanitize=address,undefined', '-fno-omit-frame-pointer', str(source), '-o', str(out / 'sanitized')], out / 'sanitized-build.txt')
assert b'STORAGE_SMU_TEST=PASS' in run([str((out / 'sanitized').resolve())], out / 'sanitized.txt')
arm = 'not run: native-only'
if not a.native_only:
    run(['aarch64-linux-gnu-gcc', '-std=c11', '-static', '-O2', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(out / 'arm64')], out / 'arm64-build.txt')
    assert b'STORAGE_SMU_TEST=PASS' in run(['qemu-aarch64', '-cpu', 'cortex-a53', str(out / 'arm64')], out / 'arm64.txt')
    arm = 'PASS'
r = {'result': 'PASS', 'source_sha256': sha(a.source.read_bytes()),
     'header_sha256': sha(a.header.read_bytes()), 'binding_sha256': sha(a.binding.read_bytes()),
     'binding_preflight': '7570/7870 pair present before full compile; full dt-schema still mandatory',
     'function_sha256': sha(function.encode()),
     'runner_sha256': sha(Path(__file__).read_bytes()), 'ARM64': arm, 'ASan_UBSan': 'PASS',
     'permission7570': '0xf1 OEM full bypass; not NAND write protection',
     'FMP_security': 'SMC0xc2001810/SECURITY8/EMMC0_0x13541000/DESC_OFF0 before MMIO',
     'failure_controls': 'negative/positive firmware errors, mismatched readback, wrong layout; caller propagation checked in source gate',
     'other_Exynos_SMU': 'existing0x71 unchanged; no firmware call',
     'boundary': 'Actual function with firmware/MMIO/OF mocks. No real SMC, firmware implementation, SMU enforcement, DMA or storage read acceptance.'}
(out / 'provenance.json').write_text(json.dumps(r, indent=2) + '\n')
print(json.dumps(r))
