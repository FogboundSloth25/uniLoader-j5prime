#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""CI-only actual-loader simplefb/fbcon test; no kernel rebuild or phone image."""
from pathlib import Path
import datetime, gzip, hashlib, importlib.util, json, os, re, struct
import subprocess, tempfile, time, zlib

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'dist/on5xelte-framebuffer-audit'
BASE = ROOT / 'artifacts/on5xelte-framebuffer-audit/base'
BASE_COMMIT = '3b9a0e2842403369d94f36b4666ae5ac7bf00dc8'
sha = lambda b: hashlib.sha256(b).hexdigest()
read_json = lambda p: json.loads(p.read_text())

def run(argv, **kwargs):
    return subprocess.run(argv, check=True, **kwargs)

def save_json(p, data):
    p.write_text(json.dumps(data, indent=2) + '\n')

def add_initramfs_file(original, name, data):
    """Retain every old newc record verbatim; insert one observer before trailer."""
    raw = gzip.decompress(original); at = 0
    while True:
        assert raw[at:at+6] == b'070701'
        fields = [int(raw[at+6+i*8:at+14+i*8],16) for i in range(13)]
        end_name = at+110+fields[11]
        old_name = raw[at+110:end_name-1].decode()
        assert old_name.lstrip('./') != name
        if old_name == 'TRAILER!!!': break
        at = ((end_name+3)&~3)+fields[6]; at=(at+3)&~3
    fields=[0x7ffffffe,0o100755,0,0,1,0,len(data),0,0,0,0,len(name)+1,0]
    item=b'070701'+b''.join(f'{v:08x}'.encode() for v in fields)+name.encode()+b'\0'
    item+=bytes((-len(item))%4); item+=data;item+=bytes((-len(item))%4)
    return gzip.compress(raw[:at]+item+raw[at:],compresslevel=9,mtime=0)

def png(path, data):
    rows=[]
    for y in range(1280):
        row=data[y*2880:(y+1)*2880]
        rgb=bytearray(2160)
        rgb[0::3]=row[2::4];rgb[1::3]=row[1::4];rgb[2::3]=row[0::4]
        rows.append(b'\0'+rgb)
    def chunk(t,b):return struct.pack('>I',len(b))+t+b+struct.pack('>I',zlib.crc32(t+b)&0xffffffff)
    path.write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',720,1280,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b''.join(rows),9))+chunk(b'IEND',b''))

def observe(loader, case, enabled, QMP):
    before=case/'before-tty.bin';after=case/'after-tty.bin';qmp=None
    with tempfile.TemporaryDirectory(prefix='fb-audit-') as tmp:
        sock=Path(tmp)/'qmp.sock'
        cmd=['qemu-system-aarch64','-machine','virt,gic-version=2','-cpu','cortex-a53','-smp','1','-m','1024M','-display','none','-monitor','none','-serial','stdio','-nic','none','-no-reboot','-S','-qmp',f'unix:{sock},server=on,wait=off','-kernel',str(loader)]
        save_json(case/'command.json',cmd)
        with (case/'console.txt').open('wb') as log:
            proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT)
            try:
                deadline=time.monotonic()+10
                while not sock.exists():
                    assert proc.poll() is None and time.monotonic()<deadline,'QEMU start failed'
                    time.sleep(.05)
                qmp=QMP(sock)
                qmp.call('pmemsave',{'val':0x67000000,'size':0x384000,'filename':str(case/'initial.bin')})
                assert (case/'initial.bin').read_bytes()==bytes(0x384000)
                qmp.call('cont');deadline=time.monotonic()+40;sent=False;captured=False;result=None
                while time.monotonic()<deadline:
                    assert proc.poll() is None,'QEMU exited before observation'
                    time.sleep(.1);text=(case/'console.txt').read_text(errors='replace')
                    assert not any(s in text for s in ['Kernel panic','EARLY EL1 EXCEPTION','FB_AUDIT_FAIL','ioremap on RAM','ioremap attempted on RAM','failed to reserve memory']),text[-3000:]
                    if 'FB_AUDIT_BEFORE_TTY_WRITE' in text and not sent:
                        qmp.call('stop')
                        qmp.call('pmemsave',{'val':0x67000000,'size':0x384000,'filename':str(before)})
                        (case/'registers-before.txt').write_text(qmp.call('human-monitor-command',{'command-line':'info registers'}))
                        qmp.call('cont');proc.stdin.write(b'GO\n');proc.stdin.flush();sent=True
                    if 'FB_AUDIT_AFTER_TTY_WRITE' in text and not captured:
                        assert sent and 'ON5XELTE ALPINE INIT REACHED' not in text
                        qmp.call('stop')
                        qmp.call('pmemsave',{'val':0x67000000,'size':0x384000,'filename':str(after)})
                        (case/'registers-after.txt').write_text(qmp.call('human-monitor-command',{'command-line':'info registers'}))
                        old=before.read_bytes();new=after.read_bytes()
                        assert len(old)==len(new)==0x384000
                        if enabled:
                            assert 'fb0: simplefb registered!' in text
                            assert 'mode=720x1280x32, linelength=2880' in text
                            for value in ['reg=00000000670000000000000000384000','width=000002d0','height=00000500','stride=00000b40','format=a8r8g8b8']:
                                assert 'FB_AUDIT_DT_'+value in text, 'Runtime DT differs: '+value
                            assert 'FB_AUDIT_BOUND=' in text and 'FB_AUDIT_TTY_WRITE_DONE' in text
                            assert new!=old,'tty0 did not change framebuffer pixels'
                            assert sum(a!=b for a,b in zip(old,new))>200,'No meaningful text pixel change'
                        else:
                            assert 'fb0: simplefb registered!' not in text and 'FB_AUDIT_NO_CONSUMER' in text
                            assert old==new==bytes(0x384000)
                        changed=[i//4 for i in range(0,len(old),4) if old[i:i+4]!=new[i:i+4]]
                        bounds=[min(x%720 for x in changed),min(x//720 for x in changed),max(x%720 for x in changed)+1,max(x//720 for x in changed)+1] if changed else None
                        if enabled:
                            assert bounds[2]<=8*len('VALIDLOADER FRAMEBUFFER HANDOFF VERIFIED') and bounds[3]<=16,'Changes outside the expected single line'
                        png(case/'framebuffer.png',new)
                        result={'result':'PASS','expected_framebuffer_bound':enabled,'before_tty_sha256':sha(old),'after_tty_sha256':sha(new),'changed_bytes':sum(a!=b for a,b in zip(old,new)),'changed_pixel_bounds':bounds,'snapshot_before_original_init':True,'actual_Alpine_init':False,'boundary':'QEMU RAM/software/PL011 only; Samsung DECON/panel/TrustZone not emulated'}
                        captured=True;qmp.call('cont');proc.stdin.write(b'CONTINUE\n');proc.stdin.flush()
                    if captured and 'FB_AUDIT_RUNTIME_PASS' in text and 'ON5XELTE ALPINE INIT REACHED' in text and 'Alpine release: 3.24.4' in text:
                        result['actual_Alpine_init']=True
                        save_json(case/'result.json',result);return result
                raise RuntimeError('Required driver/tty0/pixels/init observations timed out')
            finally:
                if qmp:
                    save_json(case/'qmp-transcript.json',qmp.transcript);qmp.close()
                proc.terminate()
                try:proc.wait(timeout=5)
                except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)

def main():
    os.chdir(ROOT);OUT.mkdir(parents=True,exist_ok=True);BASE.mkdir(parents=True,exist_ok=True)
    repo=os.environ['GITHUB_REPOSITORY']
    r=json.loads(subprocess.check_output(['gh','api',f'repos/{repo}/actions/runs/47178430383']))
    assert r['head_sha']==BASE_COMMIT and r['status']=='completed' and r['conclusion']=='success'
    save_json(OUT/'baseline-run.json',r)
    run(['gh','run','download','47178430383','--repo',repo,'--name',f'on5xelte-mmu-on-stamp-{BASE_COMMIT}','--dir',str(BASE)])
    run(['sha256sum','--check','SHA256SUMS'],cwd=BASE)
    run(['git','fetch','--depth=1','origin',BASE_COMMIT])
    run(['git','diff','--exit-code',BASE_COMMIT,'HEAD','--','arch','board','soc','main','drivers','lib','include','Makefile','Kconfig'])
    manifest=read_json(BASE/'manifest.json');layout=read_json(BASE/'stamp-layout.json')
    image=(BASE/'kernel-input/Image').read_bytes();assert sha(image)==manifest['embedded_payloads']['kernel']['sha256']
    control=bytearray(image);site=layout['probe_branch_offset']
    assert struct.unpack_from('<I',control,site)[0]==int(layout['branch_word'],16)
    struct.pack_into('<I',control,site,0xd503201f)
    assert bytes(control)==(BASE/'qemu/probe-disabled-Image').read_bytes()
    observer=(ROOT/'scripts/ci/on5xelte-framebuffer-audit-init').read_bytes()
    initramfs=add_initramfs_file((BASE/'kernel-input/initramfs.cpio.gz').read_bytes(),'audit-init',observer)
    (OUT/'audit-init').write_bytes(observer)
    (OUT/'probe-disabled-Image').write_bytes(control);(OUT/'audit-initramfs.cpio.gz').write_bytes(initramfs)
    spec=importlib.util.spec_from_file_location('mmu_qmp',ROOT/'scripts/ci/on5xelte-mmu-on-stamp-qemu.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    results={}
    for name,enabled,translate in [('disabled',False,True),('untranslated',False,False),('enabled',True,True)]:
        consumer=name!='disabled'
        case=OUT/name;case.mkdir()
        dt=(BASE/'qemu/virt.dts').read_text()
        # Match phone framebuffer values/extent; encode size with the generic root two-cell convention.
        dt=dt.replace('/memreserve/ 0x67000000 0x384000;','')
        args=f'console=tty0 console=ttyAMA0,115200 rdinit=/audit-init maxcpus=1 loglevel=8 ignore_loglevel panic=0 fb_audit={name}'
        dt,count=re.subn(r'bootargs = "[^"]*";',f'bootargs = "{args}";',dt);assert count==1
        dt += '\n/ { reserved-memory { #address-cells = <2>; #size-cells = <2>; ranges; framebuffer@67000000 { reg = <0 0x67000000 0 0x708000>; no-map; }; }; chosen { #address-cells = <2>; #size-cells = <2>; framebuffer@67000000 { compatible = "simple-framebuffer"; reg = <0 0x67000000 0 0x384000>; width = <720>; height = <1280>; stride = <2880>; format = "a8r8g8b8"; status = "'+('okay' if consumer else 'disabled')+'"; }; }; };\n'
        if translate:
            dt=dt.replace('chosen { #address-cells = <2>; #size-cells = <2>;', 'chosen { #address-cells = <2>; #size-cells = <2>; ranges;',1)
        (case/'fixture.dts').write_text(dt)
        run(['dtc','-I','dts','-O','dtb','-o',str(case/'fixture.dtb'),str(case/'fixture.dts')])
        run(['make','ARCH=aarch64','CROSS_COMPILE=aarch64-linux-gnu-','clean'])
        (ROOT/'blob/Image').write_bytes(control);(ROOT/'blob/ramdisk').write_bytes(initramfs);(ROOT/'blob/dtb').write_bytes((case/'fixture.dtb').read_bytes())
        (ROOT/'.config').write_bytes((BASE/'qemu/production-disabled/loader.config').read_bytes())
        run(['make','ARCH=aarch64','CROSS_COMPILE=aarch64-linux-gnu-','silentoldconfig'])
        run(['make','ARCH=aarch64','CROSS_COMPILE=aarch64-linux-gnu-',f'-j{os.cpu_count()}'])
        loader=case/'uniLoader.bin';loader.write_bytes((ROOT/'uniLoader').read_bytes())
        (case/'loader.config').write_bytes((ROOT/'.config').read_bytes())
        symbols_text=subprocess.check_output(['aarch64-linux-gnu-nm','-n',str(ROOT/'uniLoader.o')]).decode();(case/'loader-symbols.txt').write_text(symbols_text)
        symbols={x[2]:int(x[0],16) for line in symbols_text.splitlines() if len(x:=line.split())==3}
        raw=loader.read_bytes();assert symbols['_image_start']==0x47000000 and struct.unpack_from('<Q',raw,8)[0]==0x80000
        embedded={}
        for k,b in {'kernel':control,'ramdisk':initramfs,'dtb':(case/'fixture.dtb').read_bytes()}.items():
            at=symbols[k]-0x47000000;assert raw[at:at+len(b)]==b;embedded[k]={'sha256':sha(b),'bytes':len(b),'offset':at}
        save_json(case/'identity.json',{'actual_entry':'validloader raw, not Linux directly','loader_sha256':sha(raw),'embedded_payloads':embedded,'substitutions':['QEMU virt board/GICv2/PL011/PSCI/RAM','probe branch NOP','same-geometry framebuffer DT plus generic board','added audit-init observer before original /init']})
        results[name]=observe(loader,case,enabled,module.QMP)
        text=(case/'console.txt').read_text()
        if name=='untranslated':
            assert 'No memory resource' in text and 'failed with error -22' in text
        else:
            assert 'No memory resource' not in text
        results[name].update(DT_consumer_enabled=consumer,chosen_identity_ranges=translate)
        save_json(case/'result.json',results[name])
    save_json(OUT/'result.json',{'result':'PASS','baseline_kernel_commit':manifest['kernel_input']['kernel_commit'],'baseline_loader_commit':BASE_COMMIT,'kernel_rebuild':False,'phone_write':False,'control_Image_sha256':sha(control),'original_Image_sha256':sha(image),'single_instruction_change':{'offset':hex(site),'old':layout['branch_word'],'new':'0xd503201f'},'cases':results,'utc':datetime.datetime.now(datetime.timezone.utc).isoformat()})
    (OUT/'SHA256SUMS').write_text(''.join(f'{sha(p.read_bytes())}  {p.relative_to(OUT)}\n' for p in sorted(OUT.rglob('*')) if p.is_file() and p.name!='SHA256SUMS'))

if __name__=='__main__':main()
