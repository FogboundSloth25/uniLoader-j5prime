#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Verify the exact SM-G570F route in the DTB actually embedded by validloader."""
from pathlib import Path
import argparse,json,subprocess

def get(dtb,node,prop,kind='x'):
 return subprocess.check_output(['fdtget','-t',kind,str(dtb),node,prop],text=True).strip().split()
def properties(dtb,node):
 return subprocess.check_output(['fdtget','-p',str(dtb),node],text=True).split()
def check(dtb):
 bus='/i2c@13840000';ts=bus+'/touchscreen@4b';pin='/pinctrl@139d0000';bank=pin+'/gpc3-gpio-bank'
 assert get(dtb,bus,'reg')==['0','13840000','100']
 assert get(dtb,bus,'compatible','s')==['samsung,exynos7570-i2c','samsung,s3c2440-i2c']
 assert get(dtb,bus,'interrupts')==['0','1a9','4']
 assert get(dtb,bus,'samsung,i2c-max-bus-freq','u')==['400000']
 assert get(dtb,ts,'compatible','s')==['samsung,on5xelte-rmi4','syna,rmi4-i2c']
 assert get(dtb,ts,'reg')==['4b'] and get(dtb,ts,'interrupts')==['2','8']
 assert get(dtb,ts,'interrupt-parent')==get(dtb,bank,'phandle')
 assert get(dtb,'/aliases','pinctrl7','s')==[pin]
 assert get(dtb,pin,'interrupts')==['0','1b8','4']
 assert get(dtb,pin+'/i2c-tsp-bus-pins','samsung,pins','s')==['gpc3-0','gpc3-1']
 assert get(dtb,pin+'/i2c-tsp-bus-pins','samsung,pin-function')==['2']
 assert get(dtb,pin+'/tsp-irq-pins','samsung,pins','s')==['gpc3-2']
 assert get(dtb,pin+'/tsp-irq-pins','samsung,pin-function')==['f']
 assert get(dtb,ts,'syna,reset-delay-ms','u')==['150']
 assert not {'reset-gpios','vdd-supply','vio-supply','firmware-name'} & set(properties(dtb,ts))
 for fn in ['11','12']:
  assert get(dtb,ts+'/rmi4-f'+fn+'@'+fn,'reg')==[fn]
  assert get(dtb,ts+'/rmi4-f'+fn+'@'+fn,'syna,sensor-type')==['1']
 return {'result':'PASS','route':'13840000.i2c/0x4b gpc3-2 low-level ATTN','pinctrl_instance':7,'input':'Dynamically discovered RMI F11/F12 Type-B direct multitouch','power':'Explicit on5xelte firmware-powered handoff, no dummy supply or new rail control','boundary':'Static DT assertion; no Exynos I2C/controller/IRQ/touch physical emulation'}
def main():
 p=argparse.ArgumentParser();p.add_argument('--dtb',required=True,type=Path);p.add_argument('--out',required=True,type=Path);a=p.parse_args();r=check(a.dtb);a.out.write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r))
if __name__=='__main__':main()
