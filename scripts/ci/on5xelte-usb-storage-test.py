#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Inspect the actual phone DTB and compiled driver's conservative profile.

This gate is not eMMC hardware emulation or physical read qualification.
"""
from pathlib import Path
import argparse,hashlib,json,re,subprocess

def get(dtb,node,prop,kind='x'):
 return subprocess.check_output(['fdtget','-t',kind,str(dtb),node,prop],text=True).strip().split()
def check(dtb,source):
 n='/mmc@13540000';p='/pinctrl@13750000'
 assert get(dtb,n,'reg')==['0','13540000','2000']
 assert get(dtb,n,'compatible','s')==['samsung,exynos7570-dw-mshc-smu','samsung,exynos7870-dw-mshc-smu']
 assert get(dtb,n,'interrupts')==['0','f5','4']
 assert get(dtb,n,'bus-width','u')==['8'] and get(dtb,n,'max-frequency','u')==['200000000']
 assert get(dtb,n,'fifo-depth','u')==['64']
 assert get(dtb,n,'samsung,dw-mshc-ciu-div')==['3']
 assert get(dtb,n,'samsung,dw-mshc-sdr-timing')==['0','2']
 assert get(dtb,n,'samsung,dw-mshc-ddr-timing')==['2','4']
 assert get(dtb,n,'samsung,dw-mshc-hs200-timing')==['0','3']
 assert get(dtb,'/aliases','mmc0','s')==[n] and get(dtb,'/aliases','pinctrl3','s')==[p]
 assert get(dtb,p,'reg')==['0','13750000','1000'] and get(dtb,p,'interrupts')==['0','fa','4']
 assert get(dtb,n,'clock-names','s')==['biu','ciu']
 assert get(dtb,n,'clocks')==get(dtb,'/clock-controller@13730000','phandle')+['3']+get(dtb,'/clock-controller@13730000','phandle')+['5']
 ph=[]
 for group,pins,pud in [('emmc-clock-pins',['gpr0-0'],'0'),('emmc-command-pins',['gpr0-1'],'3'),('emmc-data-pins',['gpr1-'+str(i) for i in range(8)],'3')]:
  path=p+'/'+group;assert get(dtb,path,'samsung,pins','s')==pins
  assert get(dtb,path,'samsung,pin-function')==['2'] and get(dtb,path,'samsung,pin-pud')==[pud] and get(dtb,path,'samsung,pin-drv')==['2'];ph+=get(dtb,path,'phandle')
 assert get(dtb,n,'pinctrl-0')==ph
 props=set(subprocess.check_output(['fdtget','-p',str(dtb),n],text=True).split())
 assert {'non-removable','no-sdio','no-sd','cap-mmc-highspeed','mmc-hs200-1_8v'} <= props
 assert not {'mmc-ddr-1_8v','mmc-ddr-3_3v','mmc-hs400-1_8v','vmmc-supply','vqmmc-supply','mmc-pwrseq','cap-mmc-hw-reset'} & props
 text=source.read_text();m=re.search(r'static const struct dw_mci_drv_data exynos7570_drv_data = \{(.*?)\n\};',text,re.S);assert m
 expected={'common_caps','init','set_ios','parse_dt','execute_tuning'}
 assert re.search(r'\.set_ios\s*=\s*dw_mci_exynos7570_set_ios',m[1])
 assert re.search(r'\.execute_tuning\s*=\s*dw_mci_exynos7570_execute_tuning',m[1])
 if 'dw_mci_exynos7570_set_data_timeout(' in text:
  expected|={'set_data_timeout','get_drto_clks'}
  assert re.search(r'\.set_data_timeout\s*=\s*dw_mci_exynos7570_set_data_timeout',m[1])
  getter='dw_mci_exynos7570_get_drto_clks' if 'static u32 dw_mci_exynos7570_get_drto_clks(' in text else 'dw_mci_exynos_get_drto_clks'
  assert re.search(r'\.get_drto_clks\s*=\s*'+getter,m[1])
 assert set(re.findall(r'\.(\w+)\s*=',m[1]))==expected
 assert '.common_caps\t\t= MMC_CAP_CMD23' in m[1]
 start=text.index('static int dw_mci_exynos_config_smu(');stop=text.index('\n}',start);body=text[start:stop]
 assert body.index('arm_smccc_smc(')<body.index('if (res.a0)')<body.index('permissions |= SDMMC_MPSCTRL_SECURE_READ_BIT')<body.index('mci_writel(')
 assert 'permissions &= ~SDMMC_MPSCTRL_NON_SECURE_WRITE_BIT' not in body
 assert '(control & 0xff) != permissions' in body
 assert 'ret = dw_mci_exynos_config_smu(host);\n\tif (ret)\n\t\treturn ret;' in text
 assert 'return dw_mci_exynos_config_smu(host);' in text
 matches=text[text.index('static const struct of_device_id dw_mci_exynos_match[]'):];assert matches.index('samsung,exynos7570-dw-mshc-smu')<matches.index('samsung,exynos7870-dw-mshc-smu')
 return {'result':'PASS','driver_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'card_bus':'HS200 SDR; eight bits; max200MHz; no DDR52/HS400','SMU':'7570 OEM FMP_SECURITY/DESC_OFF before full0xf1 bypass, firmware/readback failure propagated; physical acceptance pending','boundary':'Actual DTB and compiled-source assertions; physical eMMC reads pending'}
def main():
 p=argparse.ArgumentParser();p.add_argument('--dtb',required=True,type=Path);p.add_argument('--source',required=True,type=Path);p.add_argument('--out',required=True,type=Path);a=p.parse_args();r=check(a.dtb,a.source);a.out.write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r))
if __name__=='__main__':main()
