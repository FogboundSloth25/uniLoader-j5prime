#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actual validloader/kernel/RAM SSH service; virtio substitutes physical USB.
No guest RAM or private keys are exported. Authorization uses the public host
key read over the independently owned QEMU console, not an untrusted keyscan.
"""
from pathlib import Path
import argparse, hashlib, importlib.util, json, os, re, socket, subprocess, tempfile, time
ROOT=Path(__file__).resolve().parents[2]
def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
S=module('smp',ROOT/'scripts/ci/on5xelte-smp-verbose-qemu.py')
R=module('rootfs',ROOT/'scripts/ci/on5xelte-usb-rootfs.py')
sha=lambda b:hashlib.sha256(b).hexdigest()
def run(a,**kw):return subprocess.run(a,check=True,**kw)
def save(p,x):p.write_text(json.dumps(x,indent=2)+'\n')
def port():
    with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
def ssh(args,key,known,p,command='',**kw):
    cmd=['ssh','-F','/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=4','-o','ConnectionAttempts=1','-o','IdentityAgent=none','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+str(known),'-o','GlobalKnownHostsFile=/dev/null','-i',str(key),'-p',str(p),*args,'root@127.0.0.1',command]
    if kw.pop('hold_stdin',False):
        # A PTY test needs a live input channel. Immediate CI stdin EOF can
        # terminate the terminal session before the command emits its output.
        proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            code=proc.wait(timeout=15)
            return subprocess.CompletedProcess(cmd,code,proc.stdout.read(),proc.stderr.read())
        finally:
            if proc.poll() is None:proc.terminate();proc.wait(timeout=5)
            proc.stdin.close();proc.stdout.close();proc.stderr.close()
    return subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,**kw)
def main():
    a=argparse.ArgumentParser();a.add_argument('--out',type=Path,required=True);a.add_argument('--base',type=Path,required=True);a.add_argument('--linux','--dt-context',dest='linux',type=Path,required=True);x=a.parse_args();out=x.out.resolve();base=x.base.resolve();linux=x.linux.resolve();os.chdir(ROOT)
    run(['python3','scripts/ci/on5xelte-usb-configfs-test.py','--out',str(out/'configfs-contract.json')])
    case=out/'usb-ssh';case.mkdir();cache=out/'apk';cache.mkdir(exist_ok=True)
    lock=json.loads((R.EXPERIMENT/'apk-lock.json').read_text())
    for row in lock['packages']:
        f=cache/row['file']
        if not f.exists():
            data=R.urllib.request.urlopen(row['url'],timeout=60).read();assert len(data)==row['bytes'] and sha(data)==row['sha256'];f.write_bytes(data)
    run(['python3','scripts/ci/on5xelte-lab-build.py','--out',str(out/'lab')])
    run(['python3','scripts/ci/on5xelte-supervise-test.py','--out',str(out/'service-supervision.json')])
    with (out/'boot-update-test.txt').open('w') as log:
        run(['python3','scripts/ci/on5xelte-boot-update-test.py'],stdout=log,stderr=subprocess.STDOUT)
    smu=out/'storage-smu/provenance.json';runner=ROOT/'scripts/ci/on5xelte-usb-storage-smu-test.py'
    if not smu.exists() or json.loads(smu.read_text()).get('runner_sha256')!=sha(runner.read_bytes()):
        run(['python3',str(runner),'--source',str(out/'kernel-input/storage-driver.c'),'--header',str(out/'kernel-input/storage-driver.h'),'--binding',str(out/'kernel-input/storage-binding.yaml'),'--out',str(smu.parent)])
    smu_proof=json.loads(smu.read_text());assert smu_proof['result']=='PASS' and smu_proof['ARM64']=='PASS' and smu_proof['ASan_UBSan']=='PASS'
    assert smu_proof['source_sha256']==sha((out/'kernel-input/storage-driver.c').read_bytes()) and smu_proof['header_sha256']==sha((out/'kernel-input/storage-driver.h').read_bytes())
    assert smu_proof['binding_sha256']==sha((out/'kernel-input/storage-binding.yaml').read_bytes())
    timeout_proof_path=out/'storage-timeout/provenance.json';timeout_runner=ROOT/'scripts/ci/on5xelte-usb-storage-timeout-test.py'
    if not timeout_proof_path.exists() or json.loads(timeout_proof_path.read_text()).get('runner_sha256')!=sha(timeout_runner.read_bytes()):
        run(['python3',str(timeout_runner),'--source',str(out/'kernel-input/storage-driver.c'),'--core-source',str(out/'kernel-input/storage-core.c'),'--out',str(timeout_proof_path.parent)])
    timeout_proof=json.loads(timeout_proof_path.read_text())
    assert timeout_proof['result']=='PASS' and timeout_proof['ARM64']=='PASS' and timeout_proof['ASan_UBSan']=='PASS'
    assert timeout_proof['source_sha256']==sha((out/'kernel-input/storage-driver.c').read_bytes())
    original=(base/'kernel-input/initramfs.cpio.gz').read_bytes()
    neutral,proof=R.build(original,cache,lab_dir=out/'lab');(out/'kernel-input/usb-ssh-noauth.cpio.gz').write_bytes(neutral);save(out/'kernel-input/usb-ssh-rootfs.json',proof)
    image=(out/'kernel-input/Image').read_bytes();results={}
    with tempfile.TemporaryDirectory(prefix='validloader-ssh-private-') as tmp:
        secret=Path(tmp);key=secret/'client';wrong=secret/'wrong'
        for k in [key,wrong]:run(['ssh-keygen','-q','-t','ed25519','-N','','-C','validloader-ci-ephemeral','-f',str(k)])
        authorized=key.with_suffix('.pub').read_bytes();rootfs,_=R.build(original,cache,authorized,lab_dir=out/'lab')
        for name,ramdisk,positive in [('key-only',rootfs,True),('missing-authorization',neutral,False)]:
            c=case/name;c.mkdir();dt=(out/'qemu/quad/fixture.dts').read_text();boot='console=tty0 console=ttyAMA0,115200 rdinit=/usb-ssh-init maxcpus=4 loglevel=8 ignore_loglevel earlycon=on5xeltefb keep_bootcon fbcon=logo-count:-1 clk_ignore_unused pd_ignore_unused validloader.ci-virtio-net=1 panic=0';dt,n=re.subn(r'bootargs = "[^"]*";',lambda _: 'bootargs = "'+boot+'";',dt);assert n==1;(c/'fixture.dts').write_text(dt);run(['dtc','-I','dts','-O','dtb','-o',str(c/'fixture.dtb'),str(c/'fixture.dts')]);S.loader(c,image,(c/'fixture.dtb').read_bytes(),ramdisk,base)
            p=port();other_port=port();control_port=port();assert len({p,other_port,control_port})==3;cmd=['qemu-system-aarch64','-machine','virt,gic-version=2','-cpu','cortex-a53','-smp','4','-m','2048M','-display','none','-monitor','none','-serial','stdio','-no-reboot','-netdev',f'user,id=ssh,net=172.31.57.0/24,host=172.31.57.1,hostfwd=tcp:127.0.0.1:{p}-172.31.57.2:22','-device','virtio-net-device,netdev=ssh,mac=02:76:6c:64:00:11','-netdev',f'user,id=other,net=172.31.0.0/16,host=172.31.58.1,dhcpstart=172.31.58.20,hostfwd=tcp:127.0.0.1:{other_port}-172.31.57.2:22,hostfwd=tcp:127.0.0.1:{control_port}-172.31.57.2:2222','-device','virtio-net-device,netdev=other,mac=02:76:6c:64:00:12','-device','virtio-rng-device','-kernel',str(c/'uniLoader.bin')];save(c/'command.json',cmd)
            with (c/'console.txt').open('wb') as log:
                proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
                try:
                    deadline=time.monotonic()+120
                    while True:
                        text=(c/'console.txt').read_text(errors='replace');assert proc.poll() is None,'QEMU quit'
                        assert not any(t in text for t in ['Kernel panic','EARLY EL1 EXCEPTION','WARNING: CPU:']),text[-3000:]
                        if positive:
                            assert 'USB_SSH_FAIL:' not in text and 'USB_SSH_SERVICE_STOPPED' not in text,text[-3500:]
                            if 'USB_SSH_READY interface=vldusb0' in text:break
                        if not positive and 'USB_SSH_FAIL: no authorized public key' in text:break
                        assert time.monotonic()<deadline,'SSH startup timeout';time.sleep(.2)
                    if not positive:
                        time.sleep(1);r=ssh([],key,secret/'absent-known',p,'true');assert r.returncode!=0 and 'USB_SSH_READY' not in text;results[name]={'result':'PASS','server_refused_missing_authorization':True};continue
                    assert 'CPU_ONLINE=0-3' in text and 'CPU_PROCESSOR_RECORDS=4' in text
                    match=re.search(r'^ssh-ed25519 ([A-Za-z0-9+/=]+)(?: .*)?$',text,re.M);assert match,'Console host public key absent'
                    known=secret/'known_hosts';known.write_text(''.join(f'[127.0.0.1]:{number} ssh-ed25519 {match[1]}\n'for number in [p,other_port,control_port]))
                    # READY precedes exec by a few instructions; tolerate startup only.
                    deadline=time.monotonic()+10
                    while True:
                        r=ssh([],key,known,p,"set -e; printf 'SSH_AUTHENTICATED\\n'; cat /proc/sys/kernel/random/boot_id; cat /sys/devices/system/cpu/online")
                        if r.returncode==0:break
                        assert time.monotonic()<deadline,r.stderr.decode(errors='replace');time.sleep(.2)
                    save(c/'authenticated.json',{'returncode':r.returncode,'stdout':r.stdout.decode(errors='replace'),'stderr':r.stderr.decode(errors='replace')});lines=r.stdout.decode().splitlines();assert len(lines)==3 and lines[0]=='SSH_AUTHENTICATED' and lines[2]=='0-3' and re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',lines[1]),(r.stdout,r.stderr);boot_id=lines[1]
                    observations={'authenticated':r.stdout.decode(),'server_public_key_sha256':sha(('ssh-ed25519 '+match[1]+'\n').encode())}
                    identity=ssh([],key,known,p,'hostname; cat /etc/hostname; cat /etc/validloader-soc')
                    assert identity.returncode==0 and identity.stdout.splitlines()==[b'validloader-j5prime',b'validloader-j5prime',b'Samsung Exynos 7570'],(identity.stdout,identity.stderr)
                    observations['system_identity']=identity.stdout.decode().splitlines()
                    reset_guard=ssh([],key,known,p,'/usr/sbin/validloader-reboot recovery')
                    assert reset_guard.returncode==1 and b'handler is not bound' in reset_guard.stderr,(reset_guard.stdout,reset_guard.stderr)
                    observations['reboot_without_real_board_handler_refused']=True
                    fbdev=ssh([],key,known,p,'test -c /dev/fb0 && test -d /sys/class/graphics/fb0 && /usr/sbin/validloader-lab --probe-framebuffer')
                    assert fbdev.returncode==0 and b'FBDEV_READY ' in fbdev.stdout,(fbdev.stdout,fbdev.stderr)
                    observations['framebuffer_userspace_interface']=fbdev.stdout.decode().strip()
                    bad=ssh([],wrong,known,p,'true');assert bad.returncode!=0 and b'Permission denied' in bad.stderr;observations['wrong_client_key_rejected']=True
                    no=ssh(['-v','-o','PubkeyAuthentication=no','-o','PreferredAuthentications=password,keyboard-interactive'],key,known,p,'true');assert no.returncode!=0;methods=re.findall(rb'Authentications that can continue: ([^\r\n]+)',no.stderr);assert methods and all(m.strip()==b'publickey' for m in methods),no.stderr[-2000:];observations['password_and_keyboard_interactive_not_offered']=True
                    badknown=secret/'wrong_known_hosts';pub=wrong.with_suffix('.pub').read_text().split();badknown.write_text(f'[127.0.0.1]:{p} {pub[0]} {pub[1]}\n');badhost=ssh([],key,badknown,p,'true');assert badhost.returncode!=0 and b'Host key verification failed' in badhost.stderr;observations['wrong_host_key_rejected']=True
                    pty=ssh(['-tt'],key,known,p,'tty; exit',hold_stdin=True);save(c/'PTY.json',{'returncode':pty.returncode,'stdout':pty.stdout.decode(errors='replace'),'stderr':pty.stderr.decode(errors='replace')});assert pty.returncode==0 and b'/dev/pts/' in pty.stdout,(pty.stdout,pty.stderr);observations['PTY']=pty.stdout.decode().strip()
                    data=os.urandom(65536);up=ssh([],key,known,p,'cat >/tmp/ssh-transfer; sha256sum /tmp/ssh-transfer',input=data);assert up.returncode==0 and up.stdout.split()[0].decode()==sha(data);down=ssh([],key,known,p,'cat /tmp/ssh-transfer');assert down.returncode==0 and down.stdout==data;observations['bidirectional_RAM_transfer']={'bytes':len(data),'sha256':sha(data)}
                    # CI-only unbound server proves the second ingress and return
                    # path, before attributing rejection to SO_BINDTODEVICE.
                    before_count=ssh([],key,known,p,'cat /sys/class/net/ciother0/statistics/rx_packets');assert before_count.returncode==0
                    start_control=ssh([],key,known,p,'/usr/sbin/dropbear -F -E -s -j -k -p 172.31.57.2:2222 -r /run/dropbear/host_ed25519_key </dev/null >/run/dropbear/ci-control.log 2>&1 & echo $! >/run/dropbear/ci-control.pid');assert start_control.returncode==0,start_control.stderr
                    deadline=time.monotonic()+10
                    while True:
                        control=ssh([],key,known,control_port,"printf 'SECOND_INTERFACE_CONTROL_OK\\n'; printf 'PEER=%s\\n' \"$SSH_CONNECTION\"")
                        if control.returncode==0:break
                        assert time.monotonic()<deadline,(control.returncode,control.stdout,control.stderr)
                        time.sleep(.2)
                    lines=control.stdout.decode().splitlines();assert lines[0]=='SECOND_INTERFACE_CONTROL_OK' and lines[1].startswith('PEER=172.31.58.1 ') and lines[1].endswith(' 172.31.57.2 2222'),lines
                    after_count=ssh([],key,known,p,'cat /sys/class/net/ciother0/statistics/rx_packets');assert after_count.returncode==0 and int(after_count.stdout)>int(before_count.stdout)
                    observations['second_ingress_unbound_positive_control']=True
                    with socket.create_connection(('127.0.0.1',other_port),timeout=3) as probe:
                        probe.settimeout(4)
                        try:banner=probe.recv(512)
                        except (TimeoutError,ConnectionResetError):banner=b''
                    assert b'SSH-' not in banner,('Bound server accepted other ingress',banner)
                    rejected=ssh([],key,known,other_port,'true');assert rejected.returncode!=0 and b'Host key verification failed' not in rejected.stderr
                    observations['other_interface_rejected_before_authentication']=True
                    for reconnect in range(3):
                        again=ssh([],key,known,p,'cat /proc/sys/kernel/random/boot_id');save(c/f'reconnect-{reconnect+1}.json',{'returncode':again.returncode,'stdout':again.stdout.decode(errors='replace'),'stderr':again.stderr.decode(errors='replace')});assert again.returncode==0 and again.stdout.decode().strip()==boot_id,(again.returncode,again.stdout,again.stderr)
                    observations['independent_reconnects_same_boot']=3
                    # Kill only the owned daemon PID; its supervisor must restart
                    # it without changing the boot UUID or per-boot server key.
                    restart=ssh([],key,known,p,'kill -TERM "$(cat /run/validloader/usb.pid)"');assert restart.returncode==0
                    deadline=time.monotonic()+15
                    while True:
                        again=ssh([],key,known,p,'cat /proc/sys/kernel/random/boot_id')
                        if again.returncode==0:break
                        assert time.monotonic()<deadline,again.stderr.decode(errors='replace');time.sleep(.3)
                    assert again.stdout.decode().strip()==boot_id
                    observations['supervised_daemon_restart_same_boot_and_host_key']=True
                    results[name]={'result':'PASS',**observations};save(c/'result.json',results[name])
                finally:
                    proc.terminate()
                    try:proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
    save(case/'result.json',{'result':'PASS','cases':results,'private_keys_exported':False,'boundary':'Actual validloader/kernel/SSH; generic virtio-net is an explicit USB PHY/UDC substitution'})
    # No host/client private key or guest RAM enters the output tree.
    phones=[]
    for suffix,stage,overlays in [('', 'USB ECM SSH only', []),('-volume','USB plus volume keys',['volume-keys.dtsi']),('-keys','USB plus volume and PMIC power key',['volume-keys.dtsi','power-key.dtsi']),('-touch','USB plus volume and RMI4 touchscreen',['volume-keys.dtsi','touch.dtsi']),('-storage','USB/touch plus conservative eMMC read qualification',['volume-keys.dtsi','touch.dtsi','storage.dtsi'])]:
        phone=out/('phone-usb-ssh'+suffix);phone.mkdir();dt=(out/'phone-smp4/on5xelte-smoke.dts').read_text().replace('rdinit=/verbose-init','rdinit=/usb-ssh-init');dt+='\n'+(R.EXPERIMENT/'usb.dtsi').read_text();dt+=''.join('\n'+(R.EXPERIMENT/name).read_text() for name in overlays);(phone/'on5xelte-smoke.dts').write_text(dt)
        pre=subprocess.check_output(['aarch64-linux-gnu-gcc','-E','-P','-x','assembler-with-cpp','-nostdinc','-undef','-D__DTS__','-I'+str(linux/'include'),str(phone/'on5xelte-smoke.dts')]);(phone/'preprocessed.dts').write_bytes(pre);run(['dtc','-I','dts','-O','dtb','-o',str(phone/'on5xelte-smoke.dtb'),str(phone/'preprocessed.dts')]);validation=subprocess.run(['dt-validate','-s',str(linux/'Documentation/devicetree/bindings/processed-schema.json'),str(phone/'on5xelte-smoke.dtb')],capture_output=True,text=True);(phone/'schema-check.txt').write_text(validation.stdout+validation.stderr);assert validation.returncode==0 and not validation.stdout.strip() and not validation.stderr.strip(),validation.stdout+validation.stderr
        if suffix in ['-touch','-storage']:run(['python3','scripts/ci/on5xelte-usb-touch-test.py','--dtb',str(phone/'on5xelte-smoke.dtb'),'--out',str(out/'touch-DT-gate.json')])
        if suffix=='-storage':run(['python3','scripts/ci/on5xelte-usb-storage-test.py','--dtb',str(phone/'on5xelte-smoke.dtb'),'--source',str(out/'kernel-input/storage-driver.c'),'--out',str(out/'storage-DT-gate.json')])
        if not suffix:run(['python3','scripts/ci/on5xelte-usb-udc-test.py','--dtb',str(phone/'on5xelte-smoke.dtb'),'--out',str(out/'udc-identity-fixtures.json')])
        ident=S.loader(phone,image,(phone/'on5xelte-smoke.dtb').read_bytes(),neutral,base,phone=True)
        (phone/'kernel-input').mkdir();(phone/'kernel-input/initramfs.cpio.gz').write_bytes(neutral)
        parent=json.loads((out/'phone-smp4/manifest.json').read_text());manifest=dict(parent,**ident);manifest['loader_commit']=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip();manifest.update(purpose='linux-usb-ssh-ecm-v1',network_or_SSH=True,authorization_present=False,physical_stage=stage,qemu_usb_ssh='PASS: actual-loader authenticated SSH plus required negative controls; virtio substitutes physical USB',USB_physical='not tested',source_patch_sha256=sha((R.EXPERIMENT/'usb-cmu.patch').read_bytes()),rootfs_overlay=proof,boundary='No Exynos7570 USB/I2C/TOUCH IRQ/controller or physical input emulation. Key-neutral template refuses SSH until privately authorized.')
        manifest['restart_patch_sha256']=sha((R.EXPERIMENT/'restart.patch').read_bytes())
        manifest['storage_patch_sha256']=sha((R.EXPERIMENT/'storage.patch').read_bytes())
        manifest['kernel_input']=dict(manifest['kernel_input'],network_or_SSH=True,block_storage_support='CONFIG_BLOCK=y' in (out/'kernel-input/resolved.config').read_text().splitlines(),eMMC_node_enabled=suffix=='-storage',usb_patch_sha256=sha((R.EXPERIMENT/'usb-cmu.patch').read_bytes()),buttons_patch_sha256=sha((R.EXPERIMENT/'buttons.patch').read_bytes()),resolved_config_sha256=sha((out/'kernel-input/resolved.config').read_bytes()))
        (phone/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
        phones.append(phone)
    for d in [*phones,out]:
        (d/'SHA256SUMS').write_text(''.join(f'{sha(f.read_bytes())}  {f.relative_to(d)}\n'for f in sorted(d.rglob('*'))if f.is_file() and f.name!='SHA256SUMS'))
if __name__=='__main__':main()
