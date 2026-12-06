#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the actual shell supervisor with a disposable handover-only service."""
from pathlib import Path
import json,os,subprocess,tempfile,time

with tempfile.TemporaryDirectory(prefix='pfm-supervisor-')as tmp:
 p=Path(tmp);state=p/'state';state.mkdir();(state/'pfm-active').touch()
 child=p/'service';child.write_text('''#!/bin/sh
if [ ! -e "$VALIDLOADER_RUN_DIR/first" ]; then
 touch "$VALIDLOADER_RUN_DIR/first"
 exit 0
fi
touch "$VALIDLOADER_RUN_DIR/replacement-waiting"
while [ -e "$VALIDLOADER_RUN_DIR/pfm-active" ]; do sleep .05; done
touch "$VALIDLOADER_RUN_DIR/ready"
exec sleep 30
''');child.chmod(0o700)
 supervisor=Path(__file__).resolve().parents[2]/'experiments/on5xelte-usb-ssh/validloader-supervise'
 with (p/'log').open('w')as log:
  process=subprocess.Popen(['sh',str(supervisor),'usb',str(child)],env={**os.environ,'VALIDLOADER_RUN_DIR':str(state)},stdout=log,stderr=subprocess.STDOUT)
  try:
   deadline=time.monotonic()+3
   while not(state/'replacement-waiting').exists():
    assert time.monotonic()<deadline,'replacement incorrectly held in crash backoff';time.sleep(.01)
   assert not(state/'ready').exists(),'SSH replacement ignored PFM ownership'
   (state/'pfm-active').unlink()
   deadline=time.monotonic()+1
   while not(state/'ready').exists():
    assert time.monotonic()<deadline,'handover did not resume';time.sleep(.01)
  finally:process.terminate();process.wait(timeout=5)
 text=(p/'log').read_text();assert 'SERVICE_HANDOVER name=usb owner=pfm' in text
 assert 'SERVICE_RESTART' not in text;assert not(state/'usb.lock').exists()
print(json.dumps({'result':'PASS','count':1,'check':'actual supervisor preserves exclusive PFM ownership, resumes SSH without crash backoff, cleans up child/lock','boundary':'Disposable shell service, no USB hardware'}))
