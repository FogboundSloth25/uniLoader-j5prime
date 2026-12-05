#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Actual updater and POSIX worker fixtures; regular files substitute eMMC.

No block-device, card, USB or protection-policy emulation is claimed.
"""
import importlib.util,json,os,signal,subprocess,tempfile,time,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('boot_update',ROOT/'scripts/on5xelte-linux-boot-update.py');U=importlib.util.module_from_spec(spec);spec.loader.exec_module(U)
LIVE=(b'KERNEL=7.4.0-rc5-on5xelte-usbssh+\nBOOT_ID=11111111-2222-4333-8444-555555555555\nKERNEL_NOTES_SHA256='+b'a'*64+b'\nBOARD=samsung,on5xelte,samsung,exynos7570,\nNODE=mmcblk0p10\nSTART=124928\nSECTORS=65536\nDEV=179:10\nPARENT=/sys/devices/platform/13540000.mmc/mmc_host/mmc0/mmc0:0001/block/mmcblk0/mmcblk0p10\nMATCHES=1\nCARD_LIFE_TIME=0x01 0x01\nCARD_PRE_EOL=0x01\n')
QUALIFIED={'target':'SM-G570F/on5xelte','storage_read_qualification':'PASS','kernel_release':'7.4.0-rc5-on5xelte-usbssh+','BOOT_start_sectors':124928,'kernel_notes_sha256':'a'*64,'BOOT_bytes':U.PARTITION_BYTES,'repeated_direct_and_buffered_reads':'PASS'}

class MockSSH:
 def __init__(self,current,failure=None,probe=LIVE):
  self.disk=current+b'\xa5'*(U.PARTITION_BYTES-len(current));self.staged=None;self.worker=None;self.failure=failure;self.probe=probe;self.commands=[];self.writes=0;self.receipt=b'PENDING\n'
 def run(self,script,data=None,timeout=60):
  self.commands.append(script)
  if script==U.PROBE:return self.probe
  if data is not None:
   if data.startswith(b'#!/bin/sh'):self.worker=data
   else:self.staged=data
   return b''
  if 'nohup setsid sh /run/validloader/boot-update-' in script:
   if self.failure!='not-launched':
    self.writes+=1;self.disk=self.staged+self.disk[len(self.staged):]
    if self.failure=='prefix':self.disk=b'?'+self.disk[1:]
    if self.failure=='tail':self.disk=self.disk[:-1]+b'?'
    self.receipt=b'FAILED 1\n' if self.failure in ['prefix','tail'] else ('VERIFIED '+U.digest(self.disk)+'\n').encode()
   if self.failure in ['disconnect','launch-disconnect']:raise RuntimeError('Simulated lost launch reply')
   return b'LAUNCHED\n'
  if '/receipt' in script:
   if self.failure=='disconnect':raise RuntimeError('Transport unavailable')
   return self.receipt
  if 'dd if=/dev/mmcblk0p10' in script:return self.disk
  return b''

class UpdateTests(unittest.TestCase):
 def test_probe_rejects_absent_and_wrong_storage(self):
  for raw in [LIVE.replace(b'MATCHES=1',b'MATCHES=2'),LIVE.replace(b'START=124928',b'START=0'),LIVE.replace(b'13540000.',b'13560000.'),LIVE.replace(b'samsung,on5xelte,',b'samsung,j4lte,'),LIVE.split(b'NODE=')[0]+b'STORAGE=absent\n']:
   with self.assertRaises(ValueError):U.validate_probe(raw)
 def test_mounted_guard_exits_actual_posix_shell(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'mountinfo'
   for content,ok in [('1 2 179:10 / /boot rw - ext4 /dev/mmcblk0p10 rw\n',False),('1 2 179:11 / /elsewhere rw - ext4 /dev/mmcblk0p11 rw\n',True),(None,False)]:
    if content is None:p.unlink()
    else:p.write_text(content)
    r=subprocess.run(['sh','-c','set -eu; '+U.mount_guard('179:10',str(p))+'echo REACHED'],capture_output=True);self.assertEqual(r.returncode==0,ok);self.assertEqual(b'REACHED' in r.stdout,ok)
 def test_qualification_and_current_hash_block_writes(self):
  for qual,selected in [({},b'ANDROID!old'),(QUALIFIED,b'wrong')]:
   t=MockSSH(b'ANDROID!old')
   with tempfile.TemporaryDirectory() as tmp:
    with self.assertRaises(ValueError):U.update(t,b'ANDROID!new',selected,{},qual,Path(tmp)/'state')
    self.assertEqual(t.writes,0);self.assertIsNone(t.staged)
 def test_success_and_readonly_observe_do_not_relaunch(self):
  t=MockSSH(b'ANDROID!old')
  with tempfile.TemporaryDirectory() as tmp:
   state=Path(tmp)/'state';r=U.update(t,b'ANDROID!new-and-longer',b'ANDROID!old',{},QUALIFIED,state);self.assertEqual(r['result'],'PASS');self.assertEqual(t.writes,1);self.assertEqual((state/'BOOT-before.img').stat().st_size,U.PARTITION_BYTES);self.assertTrue(json.loads((state/'result.json').read_text())['outside_candidate_preserved']);self.assertEqual(U.observe(t,state)['result'],'PASS');self.assertEqual(t.writes,1)
   with self.assertRaises(FileExistsError):U.update(t,b'ANDROID!new',b'ANDROID!old',{},QUALIFIED,state)
   self.assertFalse(any('validloader-reboot' in c or 'rmdir ' in c for c in t.commands))
 def test_lost_launch_reply_is_recovered_by_observation(self):
  t=MockSSH(b'ANDROID!old','launch-disconnect')
  with tempfile.TemporaryDirectory() as tmp:
   state=Path(tmp)/'state';self.assertEqual(U.update(t,b'ANDROID!new',b'ANDROID!old',{},QUALIFIED,state)['result'],'PASS');self.assertEqual(t.writes,1);self.assertTrue((state/'launch-uncertain.json').exists())
 def test_missing_receipt_or_lost_transport_never_relaunches(self):
  for mode,expected_writes in [('disconnect',1),('not-launched',0)]:
   t=MockSSH(b'ANDROID!old',mode)
   with tempfile.TemporaryDirectory() as tmp:
    state=Path(tmp)/'state';r=U.update(t,b'ANDROID!new',b'ANDROID!old',{},QUALIFIED,state,wait_seconds=0);self.assertEqual(r['result'],'PENDING');self.assertEqual(t.writes,expected_writes);self.assertTrue((state/'write-intent.json').exists());self.assertFalse((state/'result.json').exists())
    t.failure=None;t.receipt=('VERIFIED '+U.digest(t.disk)+'\n').encode() if expected_writes else b'PENDING\n';U.observe(t,state);self.assertEqual(t.writes,expected_writes)
 def test_bad_readback_never_retries(self):
  for mode in ['prefix','tail']:
   t=MockSSH(b'ANDROID!old',mode)
   with tempfile.TemporaryDirectory() as tmp:
    state=Path(tmp)/'state'
    with self.assertRaises(ValueError):U.update(t,b'ANDROID!new',b'ANDROID!old',{},QUALIFIED,state)
    self.assertEqual(t.writes,1);self.assertTrue((state/'write-intent.json').exists());self.assertFalse((state/'result.json').exists())
 def test_unchanged_candidate_does_not_write(self):
  t=MockSSH(b'ANDROID!old')
  with tempfile.TemporaryDirectory() as tmp:
   r=U.update(t,b'ANDROID!old',b'ANDROID!old',{},QUALIFIED,Path(tmp)/'state');self.assertEqual(r['result'],'NO_CHANGE');self.assertEqual(t.writes,0);self.assertIsNone(t.staged)
 def test_unknown_or_worn_health_refuses_before_staging_or_write(self):
  for raw in [LIVE.replace(b'CARD_LIFE_TIME=0x01 0x01',b'CARD_LIFE_TIME=0x0b 0x0b'),LIVE.replace(b'CARD_LIFE_TIME=0x01 0x01',b'CARD_LIFE_TIME=0x00 0x01'),LIVE.replace(b'CARD_LIFE_TIME=0x01 0x01',b'CARD_LIFE_TIME=UNAVAILABLE'),LIVE.replace(b'CARD_PRE_EOL=0x01',b'CARD_PRE_EOL=0x02'),LIVE.replace(b'CARD_PRE_EOL=0x01',b'CARD_PRE_EOL=0x03')]:
   transport=MockSSH(b'ANDROID!old',probe=raw)
   with tempfile.TemporaryDirectory() as tmp:
    state=Path(tmp)/'state'
    with self.assertRaises(ValueError):U.update(transport,b'ANDROID!new',b'ANDROID!old',{},QUALIFIED,state)
    self.assertEqual(transport.writes,0);self.assertIsNone(transport.staged);self.assertFalse((state/'write-intent.json').exists())
 def test_readonly_observation_remains_available_if_health_changes(self):
  transport=MockSSH(b'ANDROID!old')
  with tempfile.TemporaryDirectory() as tmp:
   state=Path(tmp)/'state';U.update(transport,b'ANDROID!new',b'ANDROID!old',{},QUALIFIED,state);transport.probe=LIVE.replace(b'CARD_LIFE_TIME=0x01 0x01',b'CARD_LIFE_TIME=0x0b 0x0b');self.assertEqual(U.observe(transport,state)['result'],'PASS');self.assertEqual(transport.writes,1)
 def test_actual_posix_health_gate_refuses_wear_or_missing_data(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);gate=U.write_health_guard(U.validate_probe(LIVE)).replace('/sys/class/block/mmcblk0/device',str(root))
   for life,pre,ok in [('0x01 0x0a','0x01',True),('0x0b 0x0b','0x01',False),('0x00 0x01','0x01',False),('0x01 0x01','0x02',False),('0x01 0x01','0x03',False),(None,'0x01',False)]:
    p=root/'life_time'
    if life is None:p.unlink()
    else:p.write_text(life+'\n')
    (root/'pre_eol_info').write_text(pre+'\n');result=subprocess.run(['sh','-c','set -eu; '+gate+'echo REACHED'],capture_output=True);self.assertEqual(result.returncode==0,ok);self.assertEqual(b'REACHED' in result.stdout,ok)
 def test_candidate_manifest_and_size_validation(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'boot.img';p.write_bytes(b'ANDROID!new');v=p.with_suffix('.json');proof={'target':'SM-G570F/on5xelte','write_scope':['BOOT'],'BOOT_bytes':p.stat().st_size,'BOOT_sha256':U.digest(p.read_bytes())};v.write_text(json.dumps(proof));self.assertEqual(U.package(p,v)[0],p.read_bytes());proof['write_scope']=['RECOVERY'];v.write_text(json.dumps(proof))
   with self.assertRaises(ValueError):U.package(p,v)

class ActualWorkerTests(unittest.TestCase):
 def prepare(self,tmp,corrupt=False,bad_hash=False,pause=False,deny_health=False):
  root=Path(tmp);stage=root/'stage';stage.mkdir();node=root/'BOOT';image=b'ANDROID!new-'+bytes(range(256))*30;backup=b'ANDROID!old'+b'\xa5'*(U.PARTITION_BYTES-11);node.write_bytes(backup);(stage/'candidate.img').write_bytes(b'?' if bad_hash else image);lock=root/'lock';lock.mkdir();(lock/'owner').write_text(str(stage)+'\n');tools=root/'bin';tools.mkdir();flush=tools/'blockdev'
  flush.write_text('#!/bin/sh\nset -eu\ntest "$1" = --flushbufs\ntest "$2" = '+U.shlex.quote(str(node))+'\n'+('printf "?" | dd of="$2" bs=1 seek='+str(U.PARTITION_BYTES-1)+' conv=notrunc status=none\n' if corrupt else ':\n'));flush.chmod(0o700)
  guard='test -f '+U.shlex.quote(str(node))+'; '
  if pause:guard+='touch '+U.shlex.quote(str(root/'started'))+'; while ! test -f '+U.shlex.quote(str(root/'release'))+'; do sleep .02; done; '
  worker=stage/'worker.sh';worker.write_text(U.worker_script(guard,str(stage),str(node),image,U.digest(backup[len(image):]),lock=str(lock),tool_path=str(tools)+':/usr/bin:/bin',write_guard='false' if deny_health else ''));return root,stage,node,image,backup,worker
 def wait_receipt(self,stage):
  end=time.monotonic()+10
  while time.monotonic()<end:
   p=stage/'receipt'
   if p.exists() and p.read_text().startswith(('VERIFIED ','FAILED ')):return p.read_text().strip()
   time.sleep(.02)
  self.fail('Worker never reached a terminal receipt')
 def test_actual_worker_verifies_and_duplicate_claim_blocks_write(self):
  with tempfile.TemporaryDirectory() as tmp:
   root,stage,node,image,backup,worker=self.prepare(tmp);r=subprocess.run(['sh',str(worker)],capture_output=True,timeout=15);self.assertEqual(r.returncode,0,r.stderr);self.assertTrue(self.wait_receipt(stage).startswith('VERIFIED '));U.verify_readback(node.read_bytes(),image,backup);node.write_bytes(b'unchanged duplicate sentinel');r=subprocess.run(['sh',str(worker)],capture_output=True,timeout=5);self.assertEqual(r.returncode,75);self.assertEqual(node.read_bytes(),b'unchanged duplicate sentinel')
 def test_actual_worker_refuses_bad_staged_hash_before_write(self):
  with tempfile.TemporaryDirectory() as tmp:
   root,stage,node,image,backup,worker=self.prepare(tmp,bad_hash=True);r=subprocess.run(['sh',str(worker)],capture_output=True,timeout=5);self.assertNotEqual(r.returncode,0);self.assertEqual(node.read_bytes(),backup);self.assertTrue(self.wait_receipt(stage).startswith('FAILED '));self.assertTrue((root/'lock').exists())
 def test_actual_worker_detects_changed_tail_and_retains_lock(self):
  with tempfile.TemporaryDirectory() as tmp:
   root,stage,node,image,backup,worker=self.prepare(tmp,corrupt=True);r=subprocess.run(['sh',str(worker)],capture_output=True,timeout=15);self.assertNotEqual(r.returncode,0);self.assertTrue(self.wait_receipt(stage).startswith('FAILED '));self.assertTrue((root/'lock').exists())
 def test_actual_worker_health_guard_refuses_before_write(self):
  with tempfile.TemporaryDirectory() as tmp:
   root,stage,node,image,backup,worker=self.prepare(tmp,deny_health=True);result=subprocess.run(['sh',str(worker)],capture_output=True,timeout=5);self.assertNotEqual(result.returncode,0);self.assertEqual(node.read_bytes(),backup);self.assertTrue(self.wait_receipt(stage).startswith('FAILED '));self.assertTrue((root/'lock').exists())
 def test_actual_worker_survives_parent_session_hangup(self):
  with tempfile.TemporaryDirectory() as tmp:
   root,stage,node,image,backup,worker=self.prepare(tmp,pause=True);q=U.shlex.quote
   command=f'nohup setsid sh {q(str(worker))} </dev/null >{q(str(root/"worker.log"))} 2>&1 &\necho $! >{q(str(root/"worker.pid"))}\nwhile :; do sleep 1; done\n';parent=subprocess.Popen(['sh','-c',command],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
   try:
    end=time.monotonic()+5
    while time.monotonic()<end and not ((root/'started').exists() and (root/'worker.pid').exists()):time.sleep(.02)
    self.assertTrue((root/'started').exists());pid=int((root/'worker.pid').read_text());self.assertNotEqual(os.getsid(pid),parent.pid);os.killpg(parent.pid,signal.SIGHUP);parent.wait(timeout=5);(root/'release').touch();self.assertTrue(self.wait_receipt(stage).startswith('VERIFIED '));U.verify_readback(node.read_bytes(),image,backup)
   finally:
    (root/'release').touch()
    if parent.poll() is None:os.killpg(parent.pid,signal.SIGTERM);parent.wait(timeout=5)

if __name__=='__main__':unittest.main()
