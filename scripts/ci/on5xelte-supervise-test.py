#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the actual POSIX supervisor: crash/restart, duplicate exclusion, stop."""
from pathlib import Path
import argparse,json,os,signal,subprocess,tempfile,time
ROOT=Path(__file__).resolve().parents[2]
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 with tempfile.TemporaryDirectory(prefix='vld-supervise-') as td:
  d=Path(td);worker=d/'worker';worker.write_text('#!/bin/sh\necho start >>"$VALIDLOADER_RUN_DIR/starts"\nexec sleep 60\n');worker.chmod(0o755)
  env=dict(os.environ,VALIDLOADER_RUN_DIR=str(d));cmd=['sh',str(ROOT/'experiments/on5xelte-usb-ssh/validloader-supervise'),'usb',str(worker)]
  with (d/'log').open('w') as log:
   supervisor=subprocess.Popen(cmd,env=env,stdout=log,stderr=subprocess.STDOUT)
   children=[]
   def wait_for(predicate):
    deadline=time.monotonic()+8
    while not predicate():
     assert supervisor.poll() is None,'Supervisor exited early'
     assert time.monotonic()<deadline,'Supervisor fixture timeout'
     time.sleep(.05)
   try:
    wait_for(lambda:(d/'usb.pid').exists());first=int((d/'usb.pid').read_text());children.append(first)
    assert subprocess.run(cmd,env=env,capture_output=True).returncode!=0
    os.kill(first,signal.SIGKILL)
    wait_for(lambda:(d/'usb.pid').exists() and int((d/'usb.pid').read_text())!=first)
    second=int((d/'usb.pid').read_text());children.append(second)
    assert len((d/'starts').read_text().splitlines())==2
    supervisor.terminate();supervisor.wait(timeout=5)
    assert not (d/'usb.lock').exists() and not (d/'usb.pid').exists()
    for pid in children:
     try:os.kill(pid,0)
     except ProcessLookupError:continue
     raise AssertionError('Owned child remains after stop')
   finally:
    if supervisor.poll() is None:supervisor.kill();supervisor.wait()
    for pid in children:
     try:os.kill(pid,signal.SIGTERM)
     except ProcessLookupError:pass
  result={'result':'PASS','worker_crash_restart':True,'duplicate_owner_rejected':True,'stop_reaped_owned_children':True,'boundary':'Real supervisor shell and owned mock worker; no USB hardware'}
  a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
if __name__=='__main__':main()
