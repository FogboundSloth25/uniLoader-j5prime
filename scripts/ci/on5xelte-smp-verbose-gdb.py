# SPDX-License-Identifier: GPL-2.0-only
"""Executed by GDB only. Observe actual registers, PTEs and framebuffer RAM."""
import gdb
import os
import json
import struct
from pathlib import Path

CASE = Path(os.environ['ON5XELTE_AUDIT_CASE'])
SYMS = json.loads((CASE / 'symbols.json').read_text())
HISTORY = {}
REGISTER_NAMES = {}

def reg(name):
    errors=[]
    # QEMU v8.2.2 target/arm/helper.c names the AA64 EL1 cpreg SCTLR.
    names=[name,name.lower()]+(['SCTLR','sctlr'] if name=='SCTLR_EL1' else [])
    for n in names:
        try:
            value=int(gdb.parse_and_eval('$'+n))&((1<<64)-1);REGISTER_NAMES[name]=n;return value
        except Exception as e:errors.append(str(e))
    raise RuntimeError('Required CPU register unavailable '+name+str(errors))

def pointer(name):
    return int(gdb.parse_and_eval('*(unsigned long *)'+hex(SYMS[name])))

def physical(path,pa,size):
    reply=gdb.execute('monitor pmemsave '+hex(pa)+' '+hex(size)+' '+json.dumps(str(path)),to_string=True)
    with (CASE/'hmp-memory-dumps.txt').open('a') as log:log.write(str(path)+'\n'+reply+'\n')
    assert path.is_file(),'QEMU physical dump absent: '+reply
    b=path.read_bytes()
    assert len(b)==size
    return b

class Snapshot(gdb.Command):
    def __init__(self):super().__init__('on5xelte-snapshot',gdb.COMMAND_USER)
    def invoke(self,arg,from_tty):
        stage=arg.strip();out=CASE/stage;out.mkdir()
        physical(out/'framebuffer.bin',0x67000000,0x384000)
        regs={k:reg(k) for k in ['PC','TTBR0_EL1','TTBR1_EL1','TCR_EL1','MAIR_EL1','SCTLR_EL1']}
        (out/'registers.json').write_text(json.dumps({k:hex(v) for k,v in regs.items()},indent=2)+'\n')
        assert regs['SCTLR_EL1']&0x1005==0x1005
        assert not regs['TCR_EL1']&(1<<59),'C53 must use non-LPA2 walk'
        va_bits=64-((regs['TCR_EL1']>>16)&63)
        assert va_bits==48,va_bits
        level=4-((va_bits-12+8)//9)
        mask=0x0000fffffffff000;root=regs['TTBR1_EL1']&mask
        tables={};leaves=[];td=out/'tables';td.mkdir()
        def table(pa):
            assert pa%4096==0 and 0x40000000<=pa<0xc0000000
            if pa not in tables:
                assert len(tables)<4096,'Page-table snapshot exceeded bounded16MiB budget'
                tables[pa]=struct.unpack('<512Q',physical(td/(hex(pa)+'.bin'),pa,4096))
            return tables[pa]
        def walk(pa,lev,prefix,ancestors):
            assert pa not in ancestors
            span=1<<(12+9*(3-lev))
            for i,d in enumerate(table(pa)):
                if not d&1:continue
                va=prefix+i*span
                if lev<3 and d&3==3:walk(d&mask,lev+1,va,ancestors|{pa})
                else:
                    assert lev in [1,2,3]
                    pa_leaf=(d&mask)&~(span-1)
                    # Traverse every table/leaf, retaining just the framebuffer
                    # leaves needed by alias and old-VA teardown assertions.
                    if pa_leaf<0x67708000 and pa_leaf+span>0x67000000:
                        leaves.append((va,pa_leaf,span,d))
        walk(root,level,0,set())
        def lookup(va):
            va &= (1<<va_bits)-1
            found=[x for x in leaves if x[0]<=va<x[0]+x[2]]
            assert len(found)<=1
            return found[0] if found else None
        def nc(leaf):return (regs['MAIR_EL1']>>(((leaf[3]>>2)&7)*8))&255==0x44
        aliases=[]
        for leaf in leaves:
            va,pa,size,d=leaf
            if pa<0x67708000 and pa+size>0x67000000:
                assert nc(leaf),'Unexpected WB/device alias of reserved firmware framebuffer'
                aliases.append({'VA':hex(va),'PA':hex(pa),'bytes':size,'MAIR':'Normal-NC'})
        mapped=reg('X0') if stage=='temp-map' else pointer('on5xelte_fb_memory')
        if mapped:
            pages=1 if stage=='temp-map' else 900
            for i in range(pages):
                va=mapped+i*4096;l=lookup(va);assert l and nc(l)
                assert l[1]+((va&((1<<va_bits)-1))-l[0])==0x67000000+i*4096
        else:pages=0
        def framebuffer_translation(va):
            leaf=lookup(va)
            if not leaf:return False
            pa=leaf[1]+((va&((1<<va_bits)-1))-leaf[0])
            return 0x67000000<=pa<0x67708000
        if stage=='temp-map':HISTORY['temporary_VA']=mapped
        elif 'temporary_VA' in HISTORY:
            assert not framebuffer_translation(HISTORY['temporary_VA']),'Temporary early framebuffer mapping leaked'
        if stage in ['pre-smp','handoff'] and mapped:HISTORY['early_full_VA']=mapped
        if stage=='handoff':
            HISTORY['native_aliases']=[a for a in aliases if not (mapped and (mapped&((1<<va_bits)-1))<=int(a['VA'],16)<(mapped&((1<<va_bits)-1))+0x384000)]
        if stage=='before-init':
            assert pointer('on5xelte_boot_console')==0 and pointer('on5xelte_fb_memory')==0,'Early painter retained past cleanup/handoff'
            if 'early_full_VA' in HISTORY:
                assert all(not framebuffer_translation(HISTORY['early_full_VA']+i*4096) for i in range(900)),'Early full framebuffer mapping leaked after teardown'
            assert aliases==HISTORY.get('native_aliases',[]),'Unexpected framebuffer mapping survived teardown'
        report={'stage':stage,'registers':{k:hex(v) for k,v in regs.items()},'register_names':REGISTER_NAMES.copy(),'VA_bits':va_bits,'root_level':level,'mapped_pointer':hex(mapped),'verified_NC_pages':pages,'table_pages':len(tables),'mapping_scope':'TTBR1 kernel mappings','teardown_history':HISTORY.copy(),'framebuffer_aliases':aliases,'early_console_pointer':hex(pointer('on5xelte_boot_console')),'early_full_map_pointer':hex(pointer('on5xelte_fb_memory')),'result':'PASS'}
        (out/'observation.json').write_text(json.dumps(report,indent=2)+'\n')
        gdb.write('ON5XELTE_STAGE_PASS '+stage+'\n')
Snapshot()
