#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Connect only to the qualified ECM gadget on a specified physical USB port.
No default routes, forwarding, DNS, NAT, global SSH trust or unrelated network
interfaces are changed. --configure explicitly adds the phone-only /30 address.
"""
from pathlib import Path
import argparse,base64,hashlib,ipaddress,json,os,re,struct,subprocess,time
NETWORK=ipaddress.ip_network('172.31.57.0/30');HOST='172.31.57.1';PHONE='172.31.57.2'
def run(a,**kw):return subprocess.run(a,check=True,**kw)
def capture(a):return subprocess.check_output(a,text=True)
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--persistent-network-profile',action='store_true',help='Install a dedicated MAC-matched NetworkManager autoconnect profile');p.add_argument('--connect',action='store_true',help='Open an interactive SSH session after identity and connectivity validation');p.add_argument('--usb-path',default='1-7');p.add_argument('--client-key',type=Path,required=True);p.add_argument('--state-dir',type=Path,required=True);p.add_argument('--configure',action='store_true');p.add_argument('--network-manager',action='store_true',help='Use temporary active-device NetworkManager address changes');p.add_argument('--preserve-existing-ipv4',action='store_true',help='Retain existing nonoverlapping phone-interface IPv4 addresses');a=p.parse_args();assert re.fullmatch(r'\d+-\d+(?:\.\d+)*',a.usb_path);key=a.client_key.resolve();assert key.is_file() and key.stat().st_mode&0o077==0,'Client private key must be local and mode0600';state=a.state_dir.resolve();state.mkdir(parents=True,exist_ok=True);state.chmod(0o700)
 usb=Path('/sys/bus/usb/devices')/a.usb_path;assert usb.exists(),'Expected physical USB port is absent'
 def read(n):return (usb/n).read_text().strip()
 assert read('idVendor')=='1d6b' and read('idProduct')=='0104','Not the candidate ECM gadget'
 assert read('manufacturer')=='validloader' and read('product') in ('SM-G570F RAM-only USB SSH test','SM-G570F validloader USB SSH'),'Unexpected USB product'
 serial=read('serial');assert serial.startswith('validloader-ssh-key:'),'No USB-anchored host key';public=serial.split(':',1)[1];raw=base64.b64decode(public,validate=True);assert len(raw)==51 and raw[:19]==struct.pack('>I',11)+b'ssh-ed25519'+struct.pack('>I',32),'Invalid host public key'
 identity=(read('busnum'),read('devnum'),serial);physical=usb.resolve();matches=[]
 deadline=time.monotonic()+10
 while not matches:
  for dev in Path('/sys/class/net').iterdir():
   link=dev/'device'
   if link.exists() and link.resolve().is_relative_to(physical):matches.append(dev)
  if not matches:assert time.monotonic()<deadline,'No ECM netdev appeared';time.sleep(.2)
 assert len(matches)==1,'Ambiguous phone network interfaces';dev=matches[0];iface=dev.name;assert re.fullmatch(r'[a-zA-Z0-9_.:-]{1,15}',iface)
 assert (dev/'address').read_text().strip().lower()=='02:76:6c:64:00:02','Unexpected ECM host MAC'
 assert (dev/'device/driver').resolve().name=='cdc_ether','Unexpected host USB driver';ifindex=(dev/'ifindex').read_text().strip()
 def guard():
  assert identity==(read('busnum'),read('devnum'),read('serial')),'USB session changed'
  assert (dev/'ifindex').read_text().strip()==ifindex and (dev/'device').resolve().is_relative_to(physical),'Netdev identity changed'
 guard();routes=json.loads(capture(['ip','-4','-j','route','show','table','all']))
 for route in routes:
  dst=route.get('dst')
  if not dst or dst=='default' or route.get('dev')==iface:continue
  if ipaddress.ip_network(dst,strict=False).overlaps(NETWORK):raise RuntimeError('Phone subnet overlaps an existing route: '+json.dumps(route))
 before=json.loads(capture(['ip','-j','address','show','dev',iface]));addresses=before[0].get('addr_info',[])
 for addr in addresses:
  if addr['family']!='inet':continue
  if addr['local']==HOST:
   assert addr['prefixlen']==30,'Test host address has conflicting prefix'
  elif not ipaddress.ip_address(addr['local']).is_link_local:
   existing=ipaddress.ip_network(addr['local']+'/'+str(addr['prefixlen']),strict=False)
   assert a.preserve_existing_ipv4 and not existing.overlaps(NETWORK),'Existing unrelated IPv4 address; explicit disjoint-address preservation required'
 already=any(x['family']=='inet' and x['local']==HOST and x['prefixlen']==30 for x in addresses)
 if a.persistent_network_profile:
  assert a.configure and a.network_manager,'Persistent profile requires explicit NM configure mode'
  profile='validloader-usb-on5xelte'
  existing=subprocess.run(['nmcli','-g','connection.id','connection','show',profile],capture_output=True,text=True)
  properties={'802-3-ethernet.mac-address':'02:76:6C:64:00:02','ipv4.method':'manual','ipv4.addresses':HOST+'/30','ipv4.never-default':'yes','ipv4.ignore-auto-dns':'yes','ipv6.method':'disabled','connection.autoconnect':'yes','connection.autoconnect-priority':'100'}
  if existing.returncode==0:
   for prop,value in properties.items():
    actual=capture(['nmcli','--escape','no','-g',prop,'connection','show',profile]).strip()
    assert actual.casefold()==value.casefold(),'Existing named profile differs: '+prop
  else:
   guard();args=['nmcli','connection','add','type','ethernet','con-name',profile,'ifname','*']
   for prop,value in properties.items():args.extend([prop,value])
   run(args)
  (state/'persistent-profile.json').write_text(json.dumps({'id':profile,'match_MAC':'02:76:6c:64:00:02','address':HOST+'/30','default_route':False,'DNS':False,'existing_profiles_modified':False},indent=2)+'\n')
  (state/'persistent-profile.json').chmod(0o600)
 if a.configure:
  snapshot=state/'interface-before.json'
  if not snapshot.exists():
   snapshot.write_text(json.dumps({'USB_session':identity,'physical_USB_path':a.usb_path,'address_state':before,'routes':routes,'preserve_existing_ipv4':a.preserve_existing_ipv4},indent=2)+'\n');snapshot.chmod(0o600)
  if a.network_manager:
   assert 'UP' in before[0]['flags'],'NetworkManager device must already be active'
   permissions=capture(['nmcli','-t','general','permissions'])
   assert 'org.freedesktop.NetworkManager.network-control:yes' in permissions,'NetworkManager network-control permission absent'
   if not already:
    guard();run(['nmcli','device','modify',iface,'+ipv4.addresses',HOST+'/30'])
  else:
   prefix=[] if os.geteuid()==0 else ['sudo','-n']
   if 'UP' not in before[0]['flags']:
    guard();run(prefix+['ip','link','set','dev',iface,'up'])
   if not already:
    guard();run(prefix+['ip','address','add',HOST+'/30','dev',iface])
 elif not already:raise RuntimeError('Phone-only address not configured; use --configure')
 # Active-device NM changes are asynchronous. Observe address and route before
 # SSH; never retry the write merely because immediate route lookup fails.
 deadline=time.monotonic()+10
 while True:
  guard();current=json.loads(capture(['ip','-j','address','show','dev',iface]))
  present=any(x['family']=='inet' and x['local']==HOST and x['prefixlen']==30 for x in current[0].get('addr_info',[]))
  probe=subprocess.run(['ip','-4','-j','route','get',PHONE,'from',HOST],capture_output=True,text=True)
  route=json.loads(probe.stdout) if probe.returncode==0 else []
  if present and len(route)==1 and route[0]['dev']==iface and route[0].get('gateway') is None:break
  assert time.monotonic()<deadline,'Address/route is not direct to the phone'
  time.sleep(.2)
 known=state/'known_hosts';known.write_text('validloader-usb-'+a.usb_path+' ssh-ed25519 '+public+'\n');known.chmod(0o600)
 ssh=['ssh','-F','/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=5','-o','IdentityAgent=none','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+str(known),'-o','GlobalKnownHostsFile=/dev/null','-o','HostKeyAlias=validloader-usb-'+a.usb_path,'-i',str(key),'-b',HOST,'root@'+PHONE]
 command="set -e; printf 'USB_SSH_AUTHENTICATED\\n'; uname -a; cat /proc/sys/kernel/random/boot_id; printf 'CPU_ONLINE='; cat /sys/devices/system/cpu/online; printf 'CPU_RECORDS='; grep -c '^processor' /proc/cpuinfo; grep -E '^(MemTotal|MemAvailable):' /proc/meminfo; cat /proc/bus/input/devices"
 deadline=time.monotonic()+15
 while True:
  guard();r=subprocess.run(ssh+[command],capture_output=True,timeout=20)
  if r.returncode==0:break
  if time.monotonic()>=deadline:raise RuntimeError('SSH failed: '+r.stderr.decode(errors='replace'))
  time.sleep(.3)
 guard();assert r.stdout.startswith(b'USB_SSH_AUTHENTICATED\n');assert re.fullmatch(rb'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',r.stdout.splitlines()[2]),'Kernel boot UUID absent';assert b'CPU_ONLINE=0-3' in r.stdout and b'CPU_RECORDS=4' in r.stdout
 (state/'runtime.txt').write_bytes(r.stdout);(state/'runtime.txt').chmod(0o600)
 data=os.urandom(65536);upload=run(ssh+['cat >/tmp/validloader-usb-transfer; sha256sum /tmp/validloader-usb-transfer'],input=data,capture_output=True,timeout=20);assert upload.stdout.split()[0].decode()==hashlib.sha256(data).hexdigest();download=run(ssh+['cat /tmp/validloader-usb-transfer'],capture_output=True,timeout=20);assert download.stdout==data;guard()
 report={'result':'PASS','physical_USB_path':a.usb_path,'busnum':identity[0],'devnum':identity[1],'netdev':iface,'ifindex':ifindex,'host_public_key_sha256':'SHA256:'+base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip('='),'host_key_trust':'public key from candidate descriptor on independently identified physical USB port; strict SSH verification','authenticated':True,'bidirectional_RAM_bytes':65536,'bidirectional_RAM_sha256':hashlib.sha256(data).hexdigest(),'host_address_added':a.configure and not already,'scope':'Phone /30 only; no default route DNS NAT forwarding or global SSH trust changed','SSH_command':ssh}
 (state/'connection.json').write_text(json.dumps(report,indent=2)+'\n');(state/'connection.json').chmod(0o600);print(json.dumps(report,indent=2),flush=True)
 if a.connect:guard();os.execvp(ssh[0],ssh)
if __name__=='__main__':main()
