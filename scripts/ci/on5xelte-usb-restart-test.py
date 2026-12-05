#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Execute actual reboot callback C with explicit PMU mocks, never real MMIO."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


def function(source, name):
    m = re.search(r'static (?:u32|int) ' + name + r'\([^;]+?\)\n\{', source)
    assert m, name
    at = m.end(); depth = 1
    while depth:
        if source[at] == '{': depth += 1
        if source[at] == '}': depth -= 1
        at += 1
    return source[m.start():at] + '\n'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--native-only', action='store_true')
    a = p.parse_args(); a.out.mkdir(parents=True, exist_ok=True)
    source = a.source.read_text()
    functions = function(source, 'on5xelte_reboot_reason') + function(source, 'on5xelte_restart')
    fixture = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
#define NOTIFY_DONE 0
#define pr_emerg(...) ((void)0)
struct regmap { unsigned count; int fail_at; u32 offsets[3], values[3]; };
struct on5xelte_reboot { struct regmap *pmu; };
struct sys_off_data { const char *cmd; void *cb_data; };
static unsigned delays;
static int regmap_write(struct regmap *map,u32 offset,u32 value)
{
    unsigned i=map->count++; assert(i<3);
    map->offsets[i]=offset; map->values[i]=value;
    return map->fail_at==(int)i ? -5 : 0;
}
static void mdelay(unsigned ms) { assert(ms==1000);delays++; }
'''+functions+r'''
int main(void)
{
    const char *modes[]={NULL,"normal","recovery","download","unknown"};
    const u32 reasons[]={0x12345670,0x12345670,0x12345674,0x12345671,0x12345670};
    for(unsigned m=0;m<5;m++) for(int fail=-1;fail<3;fail++) {
        struct regmap map={.fail_at=fail};
        struct on5xelte_reboot ctx={.pmu=&map};
        struct sys_off_data data={.cmd=modes[m],.cb_data=&ctx};delays=0;
        assert(on5xelte_restart(&data)==NOTIFY_DONE);
        unsigned expected=fail<0?3U:(unsigned)fail+1;
        assert(map.count==expected);
        assert(map.offsets[0]==0x0808 && map.values[0]==0x12345678);
        if(map.count>1)assert(map.offsets[1]==0x080c && map.values[1]==reasons[m]);
        if(map.count>2)assert(map.offsets[2]==0x0400 && map.values[2]==1);
        assert(delays==(fail<0?1U:0U));
    }
    puts("RESTART_TEST=PASS actual callback: modes/write-order/error-stop; explicit PMU mocks");
    return 0;
}
'''
    c = a.out/'fixture.c'; c.write_text(fixture)
    def run(args): return subprocess.run(args,check=True,capture_output=True,text=True).stdout
    flags = ['-std=c11','-Wall','-Wextra','-Werror','-O2']
    native=a.out/'native';run(['cc',*flags,str(c),'-o',str(native)])
    (a.out/'native.txt').write_text(run([str(native.resolve())]))
    proof={'result':'PASS','source_sha256':hashlib.sha256(source.encode()).hexdigest(),
           'functions_sha256':hashlib.sha256(functions.encode()).hexdigest(),
           'boundary':'Actual callback C with explicit regmap/delay mocks; no PMU or physical reset emulation',
           'ARM64':'pending Actions','ASan_UBSan':'pending Actions'}
    if not a.native_only:
        assert os.environ.get('GITHUB_ACTIONS')=='true','ARM64/QEMU tests belong to Actions'
        arm=a.out/'arm64';run(['aarch64-linux-gnu-gcc',*flags,'-static','-march=armv8-a',str(c),'-o',str(arm)])
        (a.out/'arm64.txt').write_text(run(['qemu-aarch64','-cpu','cortex-a53',str(arm.resolve())]))
        san=a.out/'sanitized';run(['cc',*flags,'-g','-fsanitize=address,undefined',str(c),'-o',str(san)])
        (a.out/'sanitized.txt').write_text(run([str(san.resolve())]));proof.update(ARM64='PASS',ASan_UBSan='PASS')
    (a.out/'provenance.json').write_text(json.dumps(proof,indent=2)+'\n')
    print(json.dumps(proof))


if __name__=='__main__':main()
