#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actual validloader, live pre-SMP pixels, native Tux and PTE/control gates."""
import argparse
from pathlib import Path
import subprocess,sys,os,json,hashlib,re,struct,time,tempfile,importlib.util,zlib
ROOT=Path(__file__).resolve().parents[2]
sha=lambda b:hashlib.sha256(b).hexdigest()
read_json=lambda p:json.loads(p.read_text())

def save(p,v):p.write_text(json.dumps(v,indent=2)+'\n')
def run(a,**kw):return subprocess.run(a,check=True,**kw)
def load_module(name,path):
    s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
QMP=load_module('mmu_qmp',ROOT/'scripts/ci/on5xelte-mmu-on-stamp-qemu.py').QMP
add_file=load_module('fb_archive',ROOT/'scripts/ci/on5xelte-framebuffer-audit.py').add_initramfs_file

def config(path,changes):
    s=path.read_text()
    for k,v in changes.items():
        line='# '+k+' is not set' if v=='n' else k+'='+v
        s,n=re.subn(r'^(?:'+k+r'=.*|# '+k+r' is not set)$',line,s,flags=re.M)
        assert n<=1
        if not n:s+='\n'+line+'\n'
    (ROOT/'.config').write_text(s)

def loader(case,image,dt,ramdisk,base,phone=False,cache=False,refusal=False):
    case.mkdir(parents=True,exist_ok=True)
    run(['make','ARCH=aarch64','CROSS_COMPILE=aarch64-linux-gnu-','clean'])
    for name,b in [('Image',image),('dtb',dt),('ramdisk',ramdisk)]:(ROOT/'blob'/name).write_bytes(b)
    config_path=base/('loader.config' if phone else 'qemu/loader.config')
    changes={'CONFIG_TEXT_BASE':'0x47000000','CONFIG_LINUX_IMAGE_TEXT_OFFSET':'0x80000','CONFIG_ARM64_HANDOFF_TEST_DCACHE':'y' if cache else 'n','CONFIG_ARM64_HANDOFF_TEST_REFUSAL':'y' if refusal else 'n'}
    # Legacy artifact configs predate the accepted fast-loader symbols. Preserve
    # explicit paired-test choices, but never ask an unattended runner a question.
    original_config=config_path.read_text()
    for key,value in {'CONFIG_ARM64_INITRD_IN_PLACE':'y' if phone else 'n','CONFIG_ARM64_BOOT_TIMING':'y'}.items():
        if not re.search(r'^(?:'+key+r'=|# '+key+r' is not set)',original_config,re.M):changes[key]=value
    config(config_path,changes)
    run(['make','ARCH=aarch64','CROSS_COMPILE=aarch64-linux-gnu-','silentoldconfig'])
    run(['make','ARCH=aarch64','CROSS_COMPILE=aarch64-linux-gnu-',f'-j{os.cpu_count()}'])
    raw=(ROOT/'uniLoader').read_bytes();(case/'uniLoader.bin').write_bytes(raw)
    (case/'loader.config').write_bytes((ROOT/'.config').read_bytes())
    syms=subprocess.check_output(['aarch64-linux-gnu-nm','-n',str(ROOT/'uniLoader.o')],text=True);(case/'loader-symbols.txt').write_text(syms)
    symbols={x[2]:int(x[0],16) for line in syms.splitlines() if len(x:=line.split())==3}
    assert symbols['_image_start']==0x47000000 and struct.unpack_from('<Q',raw,8)[0]==0x80000
    payload={}
    for name,b in [('kernel',image),('dtb',dt),('ramdisk',ramdisk)]:
        at=symbols[name]-0x47000000;assert raw[at:at+len(b)]==b
        payload[name]={'offset':at,'bytes':len(b),'sha256':sha(b)}
    identity={'raw_loader_sha256':sha(raw),'raw_loader_bytes':len(raw),'embedded_payloads':payload,'phone':phone,'incoming_C1_fixture':cache,'legacy_refusal_fixture':refusal}
    save(case/'identity.json',identity);return identity

def png(path,data,height=1280):
    rows=[]
    for y in range(height):
        b=data[y*2880:(y+1)*2880];r=bytearray(2160);r[0::3]=b[2::4];r[1::3]=b[1::4];r[2::3]=b[0::4];rows.append(b'\0'+r)
    def c(t,b):return struct.pack('>I',len(b))+t+b+struct.pack('>I',zlib.crc32(t+b)&0xffffffff)
    path.write_bytes(b'\x89PNG\r\n\x1a\n'+c(b'IHDR',struct.pack('>IIBBBBB',720,height,8,2,0,0,0))+c(b'IDAT',zlib.compress(b''.join(rows),9))+c(b'IEND',b''))

def logo_data(path):
    s=path.read_text();data={}
    for k in ['data','clut']:
        m=re.search(r'logo_linux_clut224_'+k+r'\[\].*?=\s*\{(.*?)\};',s,re.S);assert m,k
        data[k]=bytes(int(x,16) for x in re.findall(r'0x([0-9a-fA-F]{2})',m[1]))
    w=int(re.search(r'\.width\s*=\s*(\d+)',s)[1]);h=int(re.search(r'\.height\s*=\s*(\d+)',s)[1]);assert len(data['data'])==w*h
    rgb=b''.join(data['clut'][(x-32)*3:(x-32)*3+3] for x in data['data']);assert len(rgb)==w*h*3
    return w,h,rgb

def check_logos(frame,n,logo):
    w,h,rgb=logo;locations=[]
    for k in range(5):
        x=k*(w+8);actual=bytearray()
        for y in range(h):
            b=frame[y*2880+x*4:y*2880+(x+w)*4];r=bytearray(w*3);r[0::3]=b[2::4];r[1::3]=b[1::4];r[2::3]=b[0::4];actual+=r
        if bytes(actual)==rgb:locations.append(x)
    assert locations==[i*(w+8) for i in range(n)],('Wrong native Tux pixels',n,locations)
    return locations

def find_early_text(frame,text,font):
    expected=[]
    for y in range(16):
        expected.append(b''.join(struct.pack('<I',0xffffffff if font[ord(c)*16+y]&(0x80>>x) else 0xff000000) for c in text for x in range(8)))
    for y in range(0,1280-15,16):
        for x in range(0,720-len(text)*8+1,8):
            if all(frame[(y+h)*2880+x*4:(y+h)*2880+x*4+len(expected[h])]==expected[h] for h in range(16)):return [x,y]
    raise AssertionError('Live early framebuffer text absent: '+text)

def gdb_script(case,syms,temp_site,missing=False):
    helper=ROOT/'scripts/ci/on5xelte-smp-verbose-gdb.py'
    s=['set pagination off','set confirm off','set architecture aarch64','set schedule-multiple on','source '+str(helper)]
    # Target is appended by the caller before these breakpoint commands.
    bp=0
    for name,address in [('temp-map',temp_site),('pre-smp',syms['smp_init']),('handoff',syms['on5xelte_earlycon_handoff']),('before-init',syms['run_init_process'])]:
        bp+=1;s+=['thbreak *'+hex(address),'commands '+str(bp),'silent','on5xelte-snapshot '+name]
        if name=='before-init':s+=['detach','quit']
        else:s+=['continue']
        s+=['end']
    if missing:
        bp+=1;s+=['thbreak *'+hex(syms['simplefb_probe']),'commands '+str(bp),'silent','set $x0 = -19','set $pc = $x30','continue','end']
    s+=['continue'];return s

def observe(case,n,syms,temp_site,font,logo,early=True,missing=False,negative=None):
    q=None;dbg=None;result=None
    with tempfile.TemporaryDirectory(prefix='on5xelte-verbose-') as tmp:
        sock=Path(tmp)/'qmp.sock';gs=Path(tmp)/'gdb.sock'
        cmd=['qemu-system-aarch64','-machine','virt,gic-version=2','-cpu','cortex-a53','-smp','4','-m','2048M','-display','none','-monitor','none','-serial','stdio','-nic','none','-no-reboot','-S','-qmp',f'unix:{sock},server=on,wait=off','-chardev',f'socket,path={gs},server=on,wait=off,id=gdb0','-gdb','chardev:gdb0','-kernel',str(case/'uniLoader.bin')]
        save(case/'command.json',cmd)
        with (case/'console.txt').open('wb') as log,(case/'gdb.stdout').open('wb') as go,(case/'gdb.stderr').open('wb') as ge:
            proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT)
            try:
                end=time.monotonic()+12
                while not sock.exists():
                    assert proc.poll() is None and time.monotonic()<end,'QEMU startup failed'
                    time.sleep(.05)
                q=QMP(sock);q.call('pmemsave',{'val':0x67000000,'size':0x384000,'filename':str(case/'initial.bin')});assert (case/'initial.bin').read_bytes()==bytes(0x384000)
                if negative:q.call('cont')
                else:
                    lines=gdb_script(case,syms,temp_site,missing);lines.insert(5,'target remote '+str(gs));(case/'observe.gdb').write_text('\n'.join(lines)+'\n');save(case/'symbols.json',syms)
                    env=os.environ.copy();env['ON5XELTE_AUDIT_CASE']=str(case)
                    dbg=subprocess.Popen(['gdb-multiarch','-nx','-batch','-x',str(case/'observe.gdb')],env=env,stdout=go,stderr=ge)
                end=time.monotonic()+100;sent=False
                while time.monotonic()<end:
                    assert proc.poll() is None,'QEMU exited before required observations'
                    time.sleep(.1);text=(case/'console.txt').read_text(errors='replace')
                    if negative:
                        token='LEGACY GUARD: refusing cache-on kernel jump' if negative=='refusal' else 'EARLY EL1 EXCEPTION'
                        if token not in text:continue
                        assert 'ON5XELTE ALPINE INIT REACHED' not in text
                        if negative=='brk':assert 'ELR=0:50000000' in text and 'ESR=f2000007' in text,text[-1500:]
                        q.call('stop');q.call('pmemsave',{'val':0x67000000,'size':0x384000,'filename':str(case/'final.bin')});assert (case/'final.bin').read_bytes()==bytes(0x384000)
                        result={'result':'PASS','expected_negative':negative,'observed':token};break
                    assert not any(x in text for x in ['Kernel panic','EARLY EL1 EXCEPTION','VERBOSE_AUDIT_FAIL','ioremap attempted on RAM','WARNING: CPU:']),text[-4000:]
                    if 'VERBOSE_AUDIT_BEFORE_SCROLL' not in text:continue
                    if not sent:
                        assert dbg.poll()==0,((case/'gdb.stdout').read_text()[-2000:],(case/'gdb.stderr').read_text()[-2000:])
                        for stage in ['pre-smp','before-init']:assert read_json(case/stage/'observation.json')['result']=='PASS'
                        pre=(case/'pre-smp/framebuffer.bin').read_bytes();live=[]
                        if early:
                            assert (case/'temp-map/observation.json').exists()
                            assert read_json(case/'temp-map/observation.json')['verified_NC_pages']==1
                            assert read_json(case/'pre-smp/observation.json')['verified_NC_pages']==900
                            live=find_early_text(pre,'Normal-NC mapping ready before SMP',font)
                        else:assert pre==bytes(0x384000),'Rejected/off early console painted unexpectedly'
                        assert f'CPU_PROCESSOR_RECORDS={n}' in text
                        assert 'CPU_ONLINE='+('0' if n==1 else '0-3') in text
                        assert 'CPU_PRESENT=0-3' in text and 'CPU_POSSIBLE=0-3' in text
                        assert 'ON5XELTE ALPINE INIT REACHED' in text and 'Alpine release: 3.24.4' in text
                        before=(case/'before-init/framebuffer.bin').read_bytes()
                        if missing:
                            assert 'no framebuffer handoff; stop before initmem release' in text
                            assert 'fb0: simplefb registered!' not in text
                            locations=[]
                        else:
                            assert 'fb0: simplefb registered!' in text
                            assert (case/'handoff/observation.json').exists()
                            if early:
                                assert read_json(case/'handoff/observation.json')['verified_NC_pages']==900
                                find_early_text((case/'handoff/framebuffer.bin').read_bytes(),f'SMP: Total of {n} processors activated.',font)
                            locations=check_logos(before,n,logo)
                        png(case/'before-init.png',before)
                        proc.stdin.write(b'SCROLL\n');proc.stdin.flush();sent=True
                    if 'VERBOSE_AUDIT_AFTER_SCROLL' in text:
                        q.call('stop');q.call('pmemsave',{'val':0x67000000,'size':0x384000,'filename':str(case/'after-scroll.bin')});after=(case/'after-scroll.bin').read_bytes()
                        if not missing:assert check_logos(after,n,logo)==locations
                        png(case/'after-scroll.png',after);png(case/'logo-preview.png',after,height=96)
                        result={'result':'PASS','CPUs_online':n,'live_early_text_before_SMP':live,'early_console_expected':early,'native_Tux_positions':locations,'native_Tux_count':0 if missing else n,'native_logo_survived_forced_text_scroll':not missing,'missing_handoff_cleanup_fixture':missing,'before_init_sha256':sha(before),'after_scroll_sha256':sha(after),'physical_boundary':'QEMU virt/C53/GICv2/PSCIHVC/PL011/RAM; phone firmware CPU_ON and scanout are separate'};break
                assert result is not None,'Required debugger/pixels/CPU/init observation timed out'
            finally:
                if q:save(case/'qmp-transcript.json',q.transcript);q.close()
                if dbg and dbg.poll() is None:
                    dbg.terminate()
                    try:dbg.wait(timeout=4)
                    except subprocess.TimeoutExpired:dbg.kill();dbg.wait(timeout=4)
                proc.terminate()
                try:proc.wait(timeout=5)
                except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
    save(case/'result.json',result);return result

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True);parser.add_argument('--base',type=Path,required=True);args=parser.parse_args();out=args.out.resolve();base=args.base.resolve();os.chdir(ROOT)
    image=(out/'kernel-input/Image').read_bytes();assert image[56:60]==b'ARM\x64'
    _,memsize=struct.unpack_from('<QQ',image,8);assert 0x50000000+max(memsize,len(image))<=0x52800000
    syms={x[2]:int(x[0],16) for line in (out/'kernel-input/System.map').read_text().splitlines() if len(x:=line.split())==3}
    for k in ['smp_init','run_init_process','simplefb_probe','on5xelte_earlycon_handoff','on5xelte_boot_console','on5xelte_fb_memory']:assert k in syms,k
    dis=(out/'kernel-input/setup-disassembly.txt').read_text();calls=re.findall(r'^\s*([0-9a-f]+):.*?\bbl\s+[0-9a-f]+\s+<(?:on5xelte_fb_map|early_memremap_prot)[^>]*>',dis,re.M);assert calls,'No verified temporary-map return site in setup';temp_site=int(calls[0],16)+4
    font_source=(out/'kernel-input/font_8x16.c').read_text();font_source=re.sub(r'/\*.*?\*/','',font_source,flags=re.S);font=bytes(int(x,16) for x in re.findall(r'0x([0-9a-fA-F]{2})\b',font_source));assert len(font)==4096 and font in image
    (out/'kernel-input/font8x16.bin').write_bytes(font);logo=logo_data(out/'kernel-input/logo_linux_clut224.c');save(out/'kernel-input/layout.json',{'temp_map_return_site':hex(temp_site),'symbols':syms,'Image_bytes':len(image),'Image_memory_size':memsize,'font_sha256':sha(font),'logo_width':logo[0],'logo_height':logo[1]})
    init=(out/'verbose-init').read_bytes();phone_rd=add_file((base/'kernel-input/initramfs.cpio.gz').read_bytes(),'verbose-init',init);(out/'kernel-input/initramfs.cpio.gz').write_bytes(phone_rd)
    qinit=init.decode();needle='while :; do sleep 60; done';assert qinit.count(needle)==1
    qinit=qinit.replace(needle,'''echo VERBOSE_AUDIT_BEFORE_SCROLL
read -r token </dev/ttyAMA0
[ "$token" = SCROLL ] || { echo VERBOSE_AUDIT_FAIL; while :; do sleep 60; done; }
i=0
while [ "$i" -lt 100 ]; do printf 'VERBOSE SCROLL CHECK %03d\\n' "$i" >/dev/tty0; i=$((i+1)); done
echo VERBOSE_AUDIT_AFTER_SCROLL
while :; do sleep 60; done''');qrd=add_file(phone_rd,'qemu-init',qinit.encode());(out/'qemu/initramfs.cpio.gz').write_bytes(qrd)
    dump=out/'qemu/generated.dtb';cmd=['qemu-system-aarch64','-machine',f'virt,gic-version=2,dumpdtb={dump}','-cpu','cortex-a53','-smp','4','-m','2048M','-display','none','-nic','none','-kernel',str(out/'kernel-input/Image'),'-initrd',str(out/'qemu/initramfs.cpio.gz'),'-append','on5xelte-ci-fixture'];save(out/'qemu/dump-command.json',cmd);run(cmd)
    run(['dtc','-I','dtb','-O','dts','-o',str(out/'qemu/base.dts'),str(dump)])
    generic=(out/'qemu/base.dts').read_text();memory=re.search(r'(memory@40000000\s*\{)(.*?)(\};)',generic,re.S);assert memory
    body,count=re.subn(r'reg = <[^;]+;', 'reg = <0 0x40000000 0 0x3e400000 0 0x80000000 0 0x40000000>;',memory[2]);assert count==1;generic=generic[:memory.start(2)]+body+generic[memory.end(2):]
    original_dt=base/'on5xelte-smoke.dtb';nodes=subprocess.check_output(['fdtget','-l',str(original_dt),'/reserved-memory'],text=True).split();res=[]
    for n in nodes:
        cells=subprocess.check_output(['fdtget','-t','x',str(original_dt),'/reserved-memory/'+n,'reg'],text=True).split();assert len(cells)==3 and cells[0]=='0'
        res.append(n+' { reg = <0 0x'+cells[1]+' 0 0x'+cells[2]+'>; no-map; };')
    reserve='reserved-memory { #address-cells=<2>; #size-cells=<2>; ranges; '+' '.join(res)+' };'
    results={}
    variants=[('single',1,True,False,False,False,None),('quad',4,True,False,False,False,None),('quad-noearly',4,False,False,False,False,None),('rejected-format',1,False,False,False,False,'format'),('missing-handoff',1,True,True,False,False,None),('cache-on',4,True,False,True,False,None),('legacy-refusal',4,False,False,True,True,'refusal'),('entry-brk',1,False,False,False,False,'brk')]
    for name,n,early,missing,cache,refusal,negative in variants:
        case=out/'qemu'/name;case.mkdir()
        dt=generic
        early_arg='earlycon=on5xeltefb ' if early or negative=='format' else ''
        argsline=f'console=tty0 console=ttyAMA0,115200 rdinit=/qemu-init maxcpus={n} loglevel=8 ignore_loglevel printk.time=1 keep_bootcon fbcon=logo-count:-1 clk_ignore_unused pd_ignore_unused panic=0 '+early_arg
        dt,count=re.subn(r'bootargs = "[^"]*";',lambda m:'bootargs = "'+argsline+'";',dt);assert count==1
        fmt='x8r8g8b8' if negative=='format' else 'a8r8g8b8'
        dt=dt.replace('/dts-v1/;','/dts-v1/;\n/memreserve/ 0x7e700000 0x100000;',1)
        dt+='\n/ { '+reserve+' chosen { #address-cells=<2>; #size-cells=<2>; ranges; validloader,earlycon-test; framebuffer@67000000 { compatible="simple-framebuffer"; reg=<0 0x67000000 0 0x384000>; width=<720>; height=<1280>; stride=<2880>; format="'+fmt+'"; status="okay"; }; }; };\n'
        (case/'fixture.dts').write_text(dt);run(['dtc','-I','dts','-O','dtb','-o',str(case/'fixture.dtb'),str(case/'fixture.dts')]);dtb=(case/'fixture.dtb').read_bytes()
        variant_image=bytearray(image)
        if negative=='brk':struct.pack_into('<I',variant_image,0,0xd42000e0)
        loader(case,variant_image,dtb,qrd,base,cache=cache,refusal=refusal)
        results[name]=observe(case,n,syms,temp_site,font,logo,early=early,missing=missing,negative=negative if negative in ['refusal','brk'] else None)
    commit=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip();ki=read_json(base/'manifest.json')['kernel_input'];ki.update(loader_project_commit=commit,baseline_kernel_project_commit=ki['loader_project_commit'],kernel_is_modified=True,kernel_build_provenance=read_json(out/'kernel-build-provenance.json'),kernel_patch_sha256=sha((out/'kernel-input/early-framebuffer.patch').read_bytes()),kernelrelease=(out/'kernel-input/kernelrelease.txt').read_text().strip(),image_memory_size=memsize,qemu_result='PASS actual loader1/4CPU early pixels/NC/handoff/native logos and controls',boundary='QEMU generic board; no physical Samsung SMP/scanout claim')
    for n in [1,4]:
        phone=out/f'phone-smp{n}';phone.mkdir();text=(base/'on5xelte-smoke.dts').read_text();new=f'console=tty0 rdinit=/verbose-init maxcpus={n} loglevel=8 ignore_loglevel printk.time=1 earlycon=on5xeltefb keep_bootcon fbcon=logo-count:-1 clk_ignore_unused pd_ignore_unused panic=0';text,count=re.subn(r'bootargs = "[^"]*";',lambda m:'bootargs = "'+new+'";',text);assert count==1
        (phone/'on5xelte-smoke.dts').write_text(text);run(['dtc','-I','dts','-O','dtb','-o',str(phone/'on5xelte-smoke.dtb'),str(phone/'on5xelte-smoke.dts')]);ident=loader(phone,image,(phone/'on5xelte-smoke.dtb').read_bytes(),phone_rd,base,phone=True)
        manifest=dict(ident,target='SM-G570F/on5xelte',purpose='linux-smp-native-logo-early-fb-v1',loader_commit=commit,kernel_input=ki,qemu_handoff='PASS',qemu_cache_fixture='PASS: legacy refusal reproduced and C1 repair reached4CPU init',qemu_entry_trace='PASS: deliberate first Image BRK caught with exact ESR/ELR; absent from phone kernel',qemu_smp_verbose='PASS: actual1/4CPU native logo/pixels/NC/scroll and teardown controls',phone_kernel_boot_tested=False,network_or_SSH=False,physical_marker='ON5XELTE ALPINE INIT REACHED',expected_online_CPUs=n,boundary='No Samsung CPU_ON/cache/display hardware emulation; actual physical acceptance pending')
        save(phone/'manifest.json',manifest)
        (phone/'SHA256SUMS').write_text(''.join(f'{sha(p.read_bytes())}  {p.relative_to(phone)}\n' for p in sorted(phone.rglob('*')) if p.is_file() and p.name!='SHA256SUMS'))
    save(out/'result.json',{'result':'PASS','kernel_commit':'fe6ff8d5d675c01793b9f051d16055dd4aa75244','kernel_patch_sha256':ki['kernel_patch_sha256'],'cases':results,'phone_write':False,'RAM':'Both verified2020MiB banks; all original firmware reservations retained','boundary':'QEMU software gates only; physically prove early text, native logos and onlineCPU masks independently'})
    (out/'SHA256SUMS').write_text(''.join(f'{sha(p.read_bytes())}  {p.relative_to(out)}\n' for p in sorted(out.rglob('*')) if p.is_file() and p.name!='SHA256SUMS'))
if __name__=='__main__':main()
