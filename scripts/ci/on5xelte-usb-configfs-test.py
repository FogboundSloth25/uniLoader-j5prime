#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Pinned ifname predicate and shell error-path regression; no USB emulation."""
from pathlib import Path
import argparse, hashlib, json, re, shlex, subprocess, tempfile
ROOT=Path(__file__).resolve().parents[2]
COMMIT='fe6ff8d5d675c01793b9f051d16055dd4aa75244'
SOURCE='drivers/usb/gadget/function/u_ether.c'
DIGEST='22bb4775068245650b36171a0fea07ec82bd1ecd5f928a49623b0c80a7a30ce2'
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path)
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    url=f'https://raw.githubusercontent.com/torvalds/linux/{COMMIT}/{SOURCE}'
    if a.source:
        data=a.source.read_bytes()
        assert hashlib.sha256(data).hexdigest()==DIGEST
    else:
        data=(ROOT/'experiments/on5xelte-usb-ssh/abi/gether_set_ifname.c').read_bytes()
        assert hashlib.sha256(data).hexdigest()=='0cb5cc58a783e674b229c9092ca95b4318e6d03689fb67f393d346e89d900963'
    text=data.decode()
    function=text.split('int gether_set_ifname(',1)[1].split('EXPORT_SYMBOL_GPL(gether_set_ifname)',1)[0]
    predicate=function[function.index("p = strchr(name, '%');"):function.index('strscpy(net->name, tmp);')]
    assert 'Require exactly one %d' in function and 'return -EINVAL;' in predicate
    script=(ROOT/'experiments/on5xelte-usb-ssh/validloader-usb-ssh').read_text()
    calls=[shlex.split(line.strip()) for line in script.splitlines() if line.strip().startswith('configfs_write ')]
    setting=next(row[2] for row in calls if row[1]=='functions/ecm.ssh/ifname')
    assert setting=='vldusb%d' and 'iface=vldusb0' in script
    assert calls[-1]==['configfs_write','UDC','$udc']
    assert 'cat "$g/functions/ecm.ssh/ifname"' in script
    helpers=script.split('# END_CONFIGFS_HELPERS',1)[0]
    cases={}
    with tempfile.TemporaryDirectory(prefix='validloader-ecm-contract-') as tmp:
        d=Path(tmp)
        # Execute the exact percent-template predicate with libc strchr.
        # This deliberately does not impersonate netdev allocation or configfs.
        c='#include <string.h>\n#include <errno.h>\nint main(int argc,char **argv) { const char *name=argv[1]; const char *p; (void)argc;\n'+predicate+'return 0; }\n'
        (d/'predicate.c').write_text(c)
        subprocess.run(['cc','-Wall','-Wextra','-Werror',str(d/'predicate.c'),'-o',str(d/'predicate')],check=True)
        for name,ok in [('vldusb0',False),(setting,True),('vldusb%s',False),('vld%d%d',False)]:
            r=subprocess.run([str(d/'predicate'),name])
            assert (r.returncode==0)==ok,(name,r.returncode)
            cases[name]='accepted' if ok else 'rejected'
        (d/'functions/ecm.ssh').mkdir(parents=True)
        command=helpers+'\ng=$1\nconfigfs_write functions/ecm.ssh/ifname '+shlex.quote(setting)+'\n'
        good=subprocess.run(['/bin/sh','-c',command,'contract',str(d)],capture_output=True,text=True)
        assert good.returncode==0 and (d/'functions/ecm.ssh/ifname').read_text()==setting+'\n'
        assert 'USB_SSH_CONFIGFS_OK=functions/ecm.ssh/ifname' in good.stdout
        (d/'functions/ecm.ssh/ifname').unlink()
        (d/'functions/ecm.ssh/ifname').symlink_to('/dev/full')
        bad=subprocess.run(['/bin/sh','-c',command+'echo UNREACHABLE\n','contract',str(d)],capture_output=True,text=True)
        assert bad.returncode!=0 and 'USB_SSH_FAIL: configfs attribute=functions/ecm.ssh/ifname status=' in bad.stdout
        assert 'USB_SSH_CONFIGFS_OK=' not in bad.stdout and 'UNREACHABLE' not in bad.stdout
    report={'result':'PASS','source':url,'source_sha256':DIGEST,'cases':cases,'attribute_error_path':'PASS: /dev/full write fails closed and names attribute','boundary':'Native extracted template predicate and POSIX shell only; no configfs, UDC, PHY or netdev allocation emulated'}
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
if __name__=='__main__':main()
