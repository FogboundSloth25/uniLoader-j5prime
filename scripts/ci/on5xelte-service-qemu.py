#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actions-only service profile: real validloader -> Linux -> kexec -> Linux.
QEMU virt/PSCI-HVC/virtio substitute the phone; no physical eMMC/USB claims.
"""
from pathlib import Path
import argparse,gzip,hashlib,importlib.util,json,os,re,shutil,struct,subprocess,sys,tempfile,time
ROOT=Path(__file__).resolve().parents[2]
E=ROOT/'experiments/on5xelte-service'
sha=lambda b:hashlib.sha256(b).hexdigest()
def module(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
def run(args,**kw):return subprocess.run(args,check=True,**kw)
def save(path,value):path.write_text(json.dumps(value,indent=2)+'\n')
S=module('service_smp_helpers',ROOT/'scripts/ci/on5xelte-smp-verbose-qemu.py')
R=module('service_rootfs_helpers',ROOT/'scripts/ci/on5xelte-usb-rootfs.py')

def service_ramdisk(original,cache,lab,binaries,authorized=None):
 neutral,proof=R.build(original,cache,authorized,lab_dir=lab)
 files={'service-init':(E/'service-init').read_bytes(),
        'usr/sbin/validloader-service':(binaries/'validloader-service').read_bytes(),
        'usr/sbin/validloader-kexec':(binaries/'validloader-kexec').read_bytes()}
 for name,data in files.items():neutral=S.add_file(neutral,name,data)
 _,_,entries=R.records(neutral)
 assert all(entries[name]['data']==data for name,data in files.items())
 return neutral,{'base_overlay':proof,'service_files':{name:sha(data)for name,data in files.items()},'ramdisk_sha256':sha(neutral),'early_screen_console':False,'PFM_Flash_backend':'not implemented in first prototype','Nura_own_DTB':'not qualified by KEXEC_FILE fixture'}

def bootargs(dts,args):
 dts,n=re.subn(r'bootargs = "[^"]*";',lambda _: 'bootargs = "'+args+'";',dts);assert n==1;return dts

def observe(case,loader,expected):
 with tempfile.TemporaryDirectory(prefix='validloader-service-qemu-') as tmp:
  sock=Path(tmp)/'qmp.sock'
  args=['qemu-system-aarch64','-machine','virt,gic-version=2','-cpu','cortex-a53','-smp','4','-m','2048M','-display','none','-monitor','none','-serial','stdio','-nic','none','-no-reboot','-S','-qmp',f'unix:{sock},server=on,wait=off','-kernel',str(loader)]
  save(case/'command.json',args);q=None;result=None
  with (case/'console.txt').open('wb') as log:
   proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT)
   try:
    deadline=time.monotonic()+15
    while not sock.exists():assert proc.poll() is None and time.monotonic()<deadline;time.sleep(.05)
    q=S.QMP(sock);q.call('cont');deadline=time.monotonic()+120;first=False;second=False
    while time.monotonic()<deadline:
     assert proc.poll() is None,'QEMU exited before required second-kernel marker'
     time.sleep(.1);text=(case/'console.txt').read_text(errors='replace')
     assert not any(t in text for t in ['Kernel panic','EARLY EL1 EXCEPTION','SERVICE_CI_FAIL','WARNING: CPU:','ioremap attempted on RAM','BUG:']),text[-4000:]
     if 'SERVICE_CI_FIRST_READY' in text and not first:
      assert 'FIRST_CPU_ONLINE=0-3' in text and 'HOTPLUG_RESTORED=0-3' in text,text[-3000:]
      q.call('stop');q.call('pmemsave',{'val':0x67000000,'size':0x384000,'filename':str(case/'before-ui.bin')})
      actual=(case/'before-ui.bin').read_bytes();assert actual==expected,'Bare centered splash was overwritten before userspace UI'
      S.png(case/'before-ui.png',actual);q.call('cont');proc.stdin.write(b'GO\n');proc.stdin.flush();first=True
     if 'SERVICE_CI_AFTER_TTY' in text and not second:
      assert first
      q.call('stop');q.call('pmemsave',{'val':0x67000000,'size':0x384000,'filename':str(case/'after-tty.bin')})
      assert (case/'after-tty.bin').read_bytes()==expected,'tty0 unexpectedly painted with fbcon disabled'
      q.call('cont');proc.stdin.write(b'KEXEC\n');proc.stdin.flush();second=True
     if 'SERVICE_CI_SECOND_READY' in text:
      assert first and second and 'KEXEC_FILE_LOAD=PASS' in text
      assert 'SECOND_CPU_ONLINE=0-3' in text and 'SECOND_PROCESSORS=4' in text,text[-3000:]
      one=re.search(r'FIRST_UUID=([^\s]+)',text);two=re.search(r'SECOND_UUID=([^\s]+)',text)
      assert one and two and one[1]!=two[1],'Independent kernel boot UUID missing or unchanged'
      q.call('stop');q.call('pmemsave',{'val':0x67000000,'size':0x384000,'filename':str(case/'second-kernel.bin')})
      assert (case/'second-kernel.bin').read_bytes()==expected,'Second kernel painted unwanted console pixels'
      result={'result':'PASS','actual_loader_centered_splash':'PASS exact shared-renderer pixels','kernel_preserved_splash_before_UI':'PASS','tty0_does_not_paint':'PASS','CPU_hotplug':'PASS CPU3 off/on and CPU0-3 restored','second_kernel':'PASS KEXEC_FILE -> distinct boot UUID, independent initramfs, four CPUs','DTB_boundary':'KEXEC_FILE uses running DTB; Nura supplied DTB remains unqualified','hardware_boundary':'Generic virt/Cortex-A53/PSCI-HVC; no Exynos USB/MMC/touch hardware emulation','framebuffer_sha256':sha(expected)}
      break
    assert result is not None,'Required splash/hotplug/second-kernel observation timed out'
   finally:
    if q:save(case/'qmp-transcript.json',q.transcript);q.close()
    proc.terminate()
    try:proc.wait(timeout=5)
    except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
  save(case/'result.json',result)
 return result

def handoff_gates(out,base,loaderbase):
 assert os.environ.get('GITHUB_ACTIONS')=='true','QEMU belongs to Actions'
 os.chdir(ROOT)
 image=(out/'kernel-input/Image').read_bytes()
 ramdisk=(out/'kernel-input/service-initramfs.cpio.gz').read_bytes()
 original=(out/'kernel-input/original-initramfs.cpio.gz').read_bytes()
 proof=json.loads((out/'service-rootfs.json').read_text())
 phone=out/'phone-service'
 phone_identity=S.loader(phone,image,(phone/'on5xelte-service.dtb').read_bytes(),ramdisk,loaderbase,phone=True)
 # CI-only independent second init, Image and initramfs, never packaged for phone.
 case=out/'service-qemu';case.mkdir();second=(E/'service-ci-second-init').read_bytes();second_rd=S.add_file(original,'service-second-init',second);(case/'second-initramfs.cpio.gz').write_bytes(second_rd)
 ci_rd=S.add_file(ramdisk,'service-ci-init',(E/'service-ci-init').read_bytes());ci_rd=S.add_file(ci_rd,'ci-Image',image);ci_rd=S.add_file(ci_rd,'ci-second-initramfs.cpio.gz',second_rd)
 dt=bootargs((base/'qemu/quad/fixture.dts').read_text(),'console=ttyAMA0,115200 rdinit=/service-ci-init maxcpus=4 loglevel=8 ignore_loglevel clk_ignore_unused pd_ignore_unused panic=0')
 (case/'fixture.dts').write_text(dt);run(['dtc','-I','dts','-O','dtb','-o',str(case/'fixture.dtb'),str(case/'fixture.dts')]);identity=S.loader(case,image,(case/'fixture.dtb').read_bytes(),ci_rd,loaderbase)
 ppm=(out/'service-native/preview/splash.ppm').read_bytes();magic,dims,limit,rgb=ppm.split(b'\n',3);assert magic==b'P6' and dims==b'720 1280' and limit==b'255';expected=bytearray(0x384000);expected[0::4]=rgb[2::3];expected[1::4]=rgb[1::3];expected[2::4]=rgb[0::3];expected[3::4]=bytes([255])*(720*1280)
 result=observe(case,case/'uniLoader.bin',bytes(expected))
 commit=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
 save(phone/'manifest.json',{'target':'SM-G570F/on5xelte','purpose':'validloader-service-prototype-v1','loader_commit':commit,'kernel_commit':'fe6ff8d5d675c01793b9f051d16055dd4aa75244','kernel_build':json.loads((out/'kernel-build-provenance.json').read_text()),**phone_identity,'authorization_present':False,'service_rootfs':proof,'software_gates':'PASS exact splash/second-kernel/strict SSH/DT/native fixtures','Nura_own_DTB':'not yet qualified','PFM_Flash':'backends not implemented','phone_physical':'pending; never infer hardware acceptance from QEMU'})
 save(out/'result.json',{'result':'PASS','source_commit':commit,'kernel_commit':'fe6ff8d5d675c01793b9f051d16055dd4aa75244','service':result,'SSH':json.loads((out/'usb-ssh/result.json').read_text()),'native':json.loads((out/'service-native/provenance.json').read_text()),'phone_write':False,'hardware':'not emulated; pending physical acceptance'})
 for directory in [phone,out]:
  (directory/'SHA256SUMS').write_text(''.join(f'{sha(f.read_bytes())}  {f.relative_to(directory)}\n'for f in sorted(directory.rglob('*'))if f.is_file() and f.name!='SHA256SUMS'))

def main():
 assert os.environ.get('GITHUB_ACTIONS')=='true','All QEMU execution belongs to GitHub Actions'
 parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True);parser.add_argument('--base',type=Path,required=True);parser.add_argument('--linux',type=Path,required=True);a=parser.parse_args();out=a.out.resolve();base=a.base.resolve();linux=a.linux.resolve();os.chdir(ROOT)
 image=(out/'kernel-input/Image').read_bytes();assert image[56:60]==b'ARM\x64';size=struct.unpack_from('<Q',image,16)[0];assert size and 0x50000000+max(len(image),size)<=0x52800000
 # New loader profile is explicit; old baseline artifacts remain untouched.
 loaderbase=out/'service-loader-base';(loaderbase/'qemu').mkdir(parents=True)
 for target,source in [(loaderbase/'loader.config',out/'baseline-loader.config'),(loaderbase/'qemu/loader.config',out/'baseline-qemu-loader.config')]:
  text=source.read_text();text=re.sub(r'^(?:CONFIG_SIMPLE_FB=.*|# CONFIG_SIMPLE_FB is not set)$','CONFIG_SIMPLE_FB=y',text,flags=re.M);text=re.sub(r'^CONFIG_ARM64_HANDOFF_TRACE=y$', '# CONFIG_ARM64_HANDOFF_TRACE is not set', text, flags=re.M);text+='\nCONFIG_CENTERED_SPLASH=y\n';target.write_text(text)
 # Reuse strict established SSH/negative controls and phone DT validations.
 (out/'qemu/quad').mkdir();shutil.copyfile(base/'qemu/quad/fixture.dts',out/'qemu/quad/fixture.dts')
 phone=out/'phone-smp4';phone.mkdir();dts=bootargs((base/'phone-smp4/on5xelte-smoke.dts').read_text(),'console=null rdinit=/verbose-init maxcpus=4 loglevel=4 clk_ignore_unused pd_ignore_unused panic=0')
 (phone/'on5xelte-smoke.dts').write_text(dts)
 parent=json.loads((base/'phone-smp4/manifest.json').read_text());parent['kernel_input'].update(kernelrelease=(out/'kernel-input/kernelrelease.txt').read_text().strip(),kernel_build_provenance=json.loads((out/'kernel-build-provenance.json').read_text()),image_memory_size=size,qemu_result='pending new quiet-profile gates')
 parent['qemu_smp_verbose']='RETIRED in quiet service profile; no early console/native Tux claim'
 save(phone/'manifest.json',parent)
 U=module('service_ssh_controls',ROOT/'scripts/ci/on5xelte-usb-ssh-qemu.py')
 oldargv=sys.argv;sys.argv=['on5xelte-usb-ssh-qemu.py','--out',str(out),'--base',str(loaderbase),'--linux',str(linux)]
 # U needs only the original ramdisk plus loader configs from its base.
 (loaderbase/'kernel-input').mkdir();shutil.copyfile(out/'kernel-input/original-initramfs.cpio.gz',loaderbase/'kernel-input/initramfs.cpio.gz')
 try:U.main()
 finally:sys.argv=oldargv
 original=(out/'kernel-input/original-initramfs.cpio.gz').read_bytes()
 ramdisk,proof=service_ramdisk(original,out/'apk',out/'lab',out/'service-native');(out/'kernel-input/service-initramfs.cpio.gz').write_bytes(ramdisk);save(out/'service-rootfs.json',proof)
 # The actual phone payload contains no test kernels, synthetic boot state or test keys.
 phone=out/'phone-service';phone.mkdir();dt=bootargs((out/'phone-usb-ssh-storage/on5xelte-smoke.dts').read_text(),'console=null rdinit=/service-init maxcpus=4 loglevel=4 clk_ignore_unused pd_ignore_unused panic=0');dt+='\n'+(ROOT/'experiments/on5xelte-usb-ssh/power-key.dtsi').read_text()+'\n'+(E/'home-key.dtsi').read_text();(phone/'on5xelte-service.dts').write_text(dt)
 pre=subprocess.check_output(['aarch64-linux-gnu-gcc','-E','-P','-x','assembler-with-cpp','-nostdinc','-undef','-D__DTS__','-I'+str(linux/'include'),str(phone/'on5xelte-service.dts')]);(phone/'preprocessed.dts').write_bytes(pre)
 run(['dtc','-I','dts','-O','dtb','-o',str(phone/'on5xelte-service.dtb'),str(phone/'preprocessed.dts')])
 v=subprocess.run(['dt-validate','-s',str(linux/'Documentation/devicetree/bindings/processed-schema.json'),str(phone/'on5xelte-service.dtb')],capture_output=True,text=True);(phone/'schema-check.txt').write_text(v.stdout+v.stderr);assert v.returncode==0 and not v.stdout.strip() and not v.stderr.strip()
 handoff_gates(out,base,loaderbase)
if __name__=='__main__':main()
