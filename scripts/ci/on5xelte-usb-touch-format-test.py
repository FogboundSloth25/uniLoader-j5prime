#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise actual patched F12 functions with explicit register/input mocks."""
from pathlib import Path
import argparse,hashlib,json,os,re,subprocess

def function(text,name):
 start=text.index('static '+('int ' if name=='rmi_f12_set_report_format' else 'void ')+name+'(');brace=text.index('{',start);depth=0
 for i in range(brace,len(text)):
  depth+=(text[i]=='{')-(text[i]=='}')
  if not depth:return text[start:i+1]
 raise ValueError('Unterminated function')

def main():
 p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--native-only',action='store_true');a=p.parse_args();out=a.out.resolve();out.mkdir(parents=True,exist_ok=True);text=a.source.read_text()
 funcs='\n'.join(function(text,n)for n in ['rmi_f12_set_report_format','rmi_f12_process_objects'])
 code=r'''
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
typedef uint8_t u8;typedef uint16_t u16;typedef uint32_t u32;
#define U16_MAX UINT16_MAX
#define min(a,b) ((a)<(b)?(a):(b))
#define dev_err(...) ((void)0)
#define dev_info(...) ((void)0)
#define F12_DATA1_BYTES_PER_OBJ 8
#define RMI_F12_OBJECT_FINGER 1
#define RMI_F12_OBJECT_STYLUS 2
#define RMI_F12_OBJECT_PALM 3
#define RMI_F12_OBJECT_UNCLASSIFIED 4
#define RMI_2D_OBJECT_NONE 0
#define RMI_2D_OBJECT_FINGER 1
#define RMI_2D_OBJECT_STYLUS 2
#define RMI_2D_OBJECT_PALM 3
#define RMI_2D_OBJECT_UNCLASSIFIED 4
#define MT_TOOL_FINGER 0
#define MT_TOOL_PEN 1
#define MT_TOOL_PALM 2
struct device {void *of_node;};
struct rmi_transport_dev {struct device *dev;};
struct rmi_device {struct rmi_transport_dev *xport;};
struct rmi_function {struct rmi_device *rmi_dev;struct device dev;struct {u16 control_base_addr;}fd;};
struct rmi_register_desc_item {u32 reg_size,num_subpackets;};
struct rmi_register_descriptor {int unused;};
struct rmi_2d_sensor_abs_object {int type,mt_tool,x,y,z,wx,wy;};
struct rmi_2d_sensor {struct rmi_2d_sensor_abs_object *objs;bool kernel_tracking;void *input,*tracking_slots,*tracking_pos;int nbr_fingers,dmax;};
struct f12_data {struct rmi_register_descriptor control_reg_desc;struct rmi_2d_sensor sensor;const struct rmi_register_desc_item *data1;};
static int reads,writes,missing,fail_read,fail_write,ignore_write,offset=3;
static u8 report=0xdf;static struct rmi_register_desc_item control={1,1};
static bool of_device_is_compatible(void *node,const char *name){(void)name;return node!=NULL;}
static const struct rmi_register_desc_item *rmi_get_register_desc_item(struct rmi_register_descriptor *d,int n){(void)d;assert(n==28);return missing?NULL:&control;}
static int rmi_register_desc_calc_reg_offset(struct rmi_register_descriptor *d,int n){(void)d;assert(n==28);return offset;}
static int rmi_read(struct rmi_device *d,u16 addr,u8 *v){(void)d;assert(addr==0x103);reads++;if(fail_read)return -EIO;*v=report;return 0;}
static int rmi_write(struct rmi_device *d,u16 addr,u8 v){(void)d;assert(addr==0x103);writes++;if(fail_write)return -EIO;if(!ignore_write)report=v;return 0;}
static unsigned get_unaligned_le16(const u8 *p){return p[0]|((unsigned)p[1]<<8);}
static int contacts,bad;
static void rmi_2d_sensor_abs_process(struct rmi_2d_sensor *s,struct rmi_2d_sensor_abs_object *o,int i){(void)s;(void)o;assert(i<5);}
static void rmi_2d_sensor_abs_report(struct rmi_2d_sensor *s,struct rmi_2d_sensor_abs_object *o,int i){(void)s;assert(i<5);if(o->type==RMI_2D_OBJECT_FINGER){contacts++;if(o->x<0||o->x>719||o->y<0||o->y>1279)bad++;}}
static void input_mt_assign_slots(void *input,...){(void)input;assert(0);}
'''+funcs+r'''
int main(void){
 struct device dev={.of_node=&dev};struct rmi_transport_dev x={&dev};struct rmi_device r={&x};struct rmi_function fn={.rmi_dev=&r,.fd={0x100}};struct f12_data f={0};
 assert(!rmi_f12_set_report_format(&fn,&f));assert(report==0xff&&reads==2&&writes==1);
 ignore_write=1;report=0xdf;assert(rmi_f12_set_report_format(&fn,&f)==-EIO);ignore_write=0;
 fail_read=1;int oldwrites=writes;assert(rmi_f12_set_report_format(&fn,&f)==-EIO&&writes==oldwrites);fail_read=0;
 fail_write=1;assert(rmi_f12_set_report_format(&fn,&f)==-EIO);fail_write=0;
 missing=1;assert(rmi_f12_set_report_format(&fn,&f)==-EINVAL);missing=0;
 control.reg_size=2;assert(rmi_f12_set_report_format(&fn,&f)==-EINVAL);control.reg_size=1;
 offset=-1;assert(rmi_f12_set_report_format(&fn,&f)==-EINVAL);offset=3;
 dev.of_node=NULL;int oldreads=reads;oldwrites=writes;assert(!rmi_f12_set_report_format(&fn,&f)&&reads==oldreads&&writes==oldwrites);dev.of_node=&dev;
 struct rmi_register_desc_item data1={40,5};struct rmi_2d_sensor_abs_object objs[5]={0};f.data1=&data1;f.sensor.objs=objs;f.sensor.nbr_fingers=5;
 u8 packet[40]={0};for(int i=0;i<5;i++){u8 *p=packet+i*8;int xx=50+i*100,yy=100+i*150;p[0]=1;p[1]=xx;p[2]=xx>>8;p[3]=yy;p[4]=yy>>8;p[5]=42;p[6]=6;p[7]=7;}
 contacts=bad=0;rmi_f12_process_objects(&f,packet,40);assert(contacts==5&&!bad);for(int i=0;i<5;i++){assert(objs[i].x==50+i*100&&objs[i].y==100+i*150&&objs[i].z==42);}
 u8 packed[35]={0};for(int i=0;i<5;i++){memcpy(packed+i*7,packet+i*8,5);memcpy(packed+i*7+5,packet+i*8+6,2);}
 contacts=bad=0;rmi_f12_process_objects(&f,packed,35);assert(contacts!=5||bad); /* reproduce the format mismatch */
 for(int i=0;i<5;i++){packet[i*8]=i==1;}contacts=bad=0;rmi_f12_process_objects(&f,packet,40);assert(contacts==1&&!bad&&objs[1].x==150&&objs[0].type==0);
 packet[8]=0;contacts=bad=0;rmi_f12_process_objects(&f,packet,40);assert(!contacts&&!bad);
 puts("F12_FORMAT_TEST=PASS actual-helper/readback/error-paths/generic-unchanged/7byte-mismatch/5contacts/independent-lifts; mocks only");return 0;
}
'''
 src=out/'fixture.c';src.write_text(code);flags=['-std=c11','-O2','-Wall','-Wextra','-Werror','-Wno-sign-compare'];native=out/'fixture-native';subprocess.run(['cc',*flags,str(src),'-o',str(native)],check=True);result=subprocess.check_output([str(native)],text=True);(out/'native.txt').write_text(result);print(result,end='')
 proof={'result':'PASS','source_sha256':hashlib.sha256(a.source.read_bytes()).hexdigest(),'functions_sha256':hashlib.sha256(funcs.encode()).hexdigest(),'boundary':'Actual F12 helper/parser C with explicit register and input-report mocks; not hardware emulation'}
 if not a.native_only:
  assert os.environ.get('GITHUB_ACTIONS')=='true','ARM64 QEMU belongs to Actions'
  arm=out/'fixture-arm64';subprocess.run(['aarch64-linux-gnu-gcc',*flags,'-static','-march=armv8-a',str(src),'-o',str(arm)],check=True);(out/'arm64.txt').write_text(subprocess.check_output(['qemu-aarch64','-cpu','cortex-a53',str(arm)],text=True))
  san=out/'fixture-sanitize';subprocess.run(['cc',*flags,'-g','-fsanitize=address,undefined',str(src),'-o',str(san)],check=True);(out/'sanitized.txt').write_text(subprocess.check_output([str(san)],text=True));proof.update(ARM64='PASS',ASan_UBSan='PASS')
 (out/'provenance.json').write_text(json.dumps(proof,indent=2)+'\n')
if __name__=='__main__':main()
