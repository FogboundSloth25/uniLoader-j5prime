#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline UDC identity controls; no physical USB emulation or sysfs writes."""
from pathlib import Path
import argparse,json,struct,subprocess,tempfile
ROOT=Path(__file__).resolve().parents[2]
HELPER=ROOT/'experiments/on5xelte-usb-ssh/validloader-find-udc'
def prop(dtb,node,name,strings=False):
    value=subprocess.check_output(['fdtget','-t','s' if strings else 'x',str(dtb),node,name],text=True).strip().split()
    return b'\0'.join(x.encode() for x in value)+b'\0' if strings else b''.join(struct.pack('>I',int(x,16))for x in value)
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--dtb',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();parent='/usb@13600000';child=parent+'/usb@0'
    properties={'#address-cells':prop(a.dtb,'/','#address-cells'),'wrapper/compatible':prop(a.dtb,parent,'compatible',True),'wrapper/ranges':prop(a.dtb,parent,'ranges'),'wrapper/#address-cells':prop(a.dtb,parent,'#address-cells'),'wrapper/#size-cells':prop(a.dtb,parent,'#size-cells'),'wrapper/core/compatible':prop(a.dtb,child,'compatible',True),'wrapper/core/reg':prop(a.dtb,child,'reg')};results=[]
    cases=[('mainline-name','13600000.usb',None,True),('legacy-suffix','13600000.dwc3',None,True),('wrong-address','13600000.usb','address',False),('wrong-core','13600000.usb','core',False),('wrong-wrapper','13600000.usb','wrapper',False),('missing-OF','13600000.usb','missing',False),('wrong-driver','13600000.usb','driver',False),('duplicate-match','13600000.usb','duplicate',False),('unexpected-extra','13600000.usb','extra',False),('empty-class','13600000.usb','empty',False)]
    for label,name,mutation,accepted in cases:
        with tempfile.TemporaryDirectory(prefix='udc fixture ') as tmp:
            t=Path(tmp);tree=t/'tree';tree.mkdir();base=t/'class';base.mkdir()
            for key,data in properties.items():
                target=tree/key;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
            if mutation=='address':(tree/'wrapper/ranges').write_bytes(struct.pack('>IIII',0,0,0x13610000,0x10000))
            if mutation=='core':(tree/'wrapper/core/compatible').write_bytes(b'other,dwc3\0')
            if mutation=='wrapper':(tree/'wrapper/compatible').write_bytes(b'samsung,exynos7870-dwusb3\0')
            def device(n,driver='dwc3',of=True):
                d=base/n/'device';d.mkdir(parents=True);target=t/'drivers'/driver;target.mkdir(parents=True,exist_ok=True);(d/'driver').symlink_to(target)
                if of:(d/'of_node').symlink_to(tree/'wrapper/core')
            if mutation!='empty':device(name,'other' if mutation=='driver' else 'dwc3',mutation!='missing')
            if mutation=='duplicate':device('another.usb')
            if mutation=='extra':device('unrelated.udc',of=False)
            run=subprocess.run(['sh',str(HELPER),str(base)],capture_output=True,text=True,timeout=5)
            assert (run.returncode==0)==accepted,(label,run.returncode,run.stdout,run.stderr)
            if accepted:assert run.stdout.strip()==name
            else:assert run.returncode==1 and 'UDC identity failed:' in run.stderr,(label,run.stderr)
            results.append({'case':label,'expected_accept':accepted,'result':'PASS','exit':run.returncode})
    a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps({'result':'PASS','source_DTB':a.dtb.name,'cases':results,'boundary':'Offline identifier/parser fixtures, not physical controller operation'},indent=2)+'\n');print('UDC identity fixtures PASS:',len(results))
if __name__=='__main__':main()
