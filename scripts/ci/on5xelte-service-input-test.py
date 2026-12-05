#!/usr/bin/env python3
"""Check final DT routes and execute the carried PMIC input callbacks (mock regmap)."""
from pathlib import Path
import argparse,json,re,subprocess,tempfile
ROOT=Path(__file__).resolve().parents[2]
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--dtb',type=Path);a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True)
 patch=(ROOT/'experiments/on5xelte-usb-ssh/buttons.patch').read_text();part=patch.split('+++ b/drivers/input/misc/s2mpu06-pwrkey.c\n',1)[1].split('diff --git ',1)[0];src='\n'.join(l[1:] for l in part.splitlines()if l.startswith('+'))
 callbacks=src[src.index('static irqreturn_t s2mpu06_pwrkey_press'):src.index('static int s2mpu06_pwrkey_probe')]
 assert re.search(r'irq_f, NULL, s2mpu06_pwrkey_release',src) and re.search(r'irq_r, NULL, s2mpu06_pwrkey_press',src)
 fixture='''#include <assert.h>
#include <stdio.h>
#define KEY_POWER 116
#define IRQ_HANDLED 1
#define BIT(n) (1U << (n))
typedef int irqreturn_t;
struct s2mpu06 { void *pmic; };
struct input_dev { struct s2mpu06 *data; int code, value, reports, syncs; };
static int read_error; static unsigned status_value;
static void input_report_key(struct input_dev *i,int c,int v){i->code=c;i->value=v;i->reports++;}
static void input_sync(struct input_dev *i){i->syncs++;}
static void *input_get_drvdata(struct input_dev *i){return i->data;}
static int regmap_read(void *map,int reg,unsigned *value){assert(map);assert(reg==6);*value=status_value;return read_error;}
'''+callbacks+'''
int main(void){struct s2mpu06 pmic={(void*)1};struct input_dev i={.data=&pmic};
assert(s2mpu06_pwrkey_press(1,&i)==IRQ_HANDLED && i.code==KEY_POWER && i.value==1 && i.syncs==1);
assert(s2mpu06_pwrkey_release(2,&i)==IRQ_HANDLED && i.value==0 && i.syncs==2);
status_value=1;assert(!s2mpu06_pwrkey_open(&i) && i.value==1);
status_value=0;assert(!s2mpu06_pwrkey_open(&i) && i.value==0);
int reports=i.reports;read_error=-5;assert(s2mpu06_pwrkey_open(&i)==-5 && i.reports==reports);
puts("POWER_CALLBACKS=PASS press/release/held-at-open/read-error; synthetic regmap, not hardware");}
'''
 f=a.out/'power-callbacks.c';f.write_text(fixture);exe=a.out/'power-callbacks';subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-Wno-unused-parameter',str(f),'-o',str(exe)],check=True);r=subprocess.run([str(exe)],check=True,capture_output=True,text=True)
 result={'result':'PASS','power_callbacks':r.stdout.strip(),'physical_input':'pending'}
 if a.dtb:
  def ints(node,prop):return [int(x,16) for x in subprocess.check_output(['fdtget','-t','x',str(a.dtb),node,prop],text=True).split()]
  def text(node,prop):return subprocess.check_output(['fdtget','-t','s',str(a.dtb),node,prop],text=True).strip()
  for node,code,pin in [('key-home',172,4),('key-volume-up',115,7),('key-volume-down',114,3)]:
   n='/gpio-keys/'+node;assert ints(n,'linux,code')==[code];g=ints(n,'gpios');assert g[1:]==[pin,1];assert ints(n,'debounce-interval')==[10]
   provider='/pinctrl@139f0000/'+('gpa2-gpio-bank'if code==114 else'gpa0-gpio-bank');assert ints(provider,'phandle')==g[:1]
  assert text('/speedy@10510000/pmic@0','compatible')=='samsung,s2mpu06-pmic'
  assert ints('/speedy@10510000/pmic@0','interrupts')==[5,8]
  assert ints('/speedy@10510000/pmic@0','interrupt-parent')==ints('/pinctrl@139f0000/gpa0-gpio-bank','phandle')
  assert ints('/speedy@10510000','interrupts')==[0,372,4]
  assert 'console=null' in text('/chosen','bootargs');result['final_DT']='PASS Home/Volume routes, PMIC aggregate and SPEEDY IRQ; registered != exercised'
 (a.out/'result.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
if __name__=='__main__':main()
