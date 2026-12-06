#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
import argparse,hashlib,json,os,signal,ssl,subprocess,sys,time
from pathlib import Path
import pfm_protocol as P
import pfm_tls as T
from pfm_backend import Backend

stopping=False
active_network_raw=None
def stop(signum,frame):
    global stopping
    stopping=True
    # Wake an idle network recv immediately on Home/mode termination. Closing
    # this socket never signals or cancels the separate native MMC process.
    if active_network_raw is not None:active_network_raw.close()

def serve(raw,config):
    global stopping
    channel=None;session=None;f=None
    try:
        channel=T.TLSChannel(raw,T.server_context(config['certificate'],config['device_key']),server=True,timeout=30);channel.handshake();f=P.Frames(channel)
        cert=ssl.PEM_cert_to_DER_cert(Path(config['certificate']).read_text());identity=hashlib.sha256(cert).hexdigest()
        session=P.Session(config['client_public_key'],config['programmer_public_key'],identity,config.get('build','PFM-v1'),lambda p,m:Backend(p,m,config))
        f.send_json(session.hello());session.authenticate(f.receive_json());f.send_json({'authorized':True})
        header=f.receive_json()
        if set(header)!={'programmer_bytes'} or type(header['programmer_bytes'])is not int or not 64<=header['programmer_bytes']<=P.MAX_PROGRAMMER+P.MAX_MANIFEST+P.PROGRAM.size+64:raise P.ProtocolError('Invalid programmer size')
        container=bytearray()
        while len(container)<header['programmer_bytes']:
            kind,data=f.receive()
            if kind!=2 or not data or len(data)>header['programmer_bytes']-len(container):raise P.ProtocolError('Invalid programmer chunk')
            container+=data
        session.load_programmer(bytes(container));f.send_json({'ready':True});b=session.backend
        while not stopping:
            request=f.receive_json()
            if set(request)!={'op','arguments'} or not isinstance(request['op'],str) or not isinstance(request['arguments'],dict):raise P.ProtocolError('Invalid command')
            op=request['op'];a=request['arguments']
            busy_marker=Path(config['state']).parent/'pfm-busy'
            busy_marker.write_text(op+'\n')
            try:
                if op=='read':
                    row,off,length=b.region(a);f.send_json({'reading':True,'bytes':length});h=hashlib.sha256()
                    for n in range(0,length,P.MAX_DATA):
                        data=b.read(row,off+n,min(P.MAX_DATA,length-n));h.update(data);f.send(2,data)
                    f.send_json({'sha256':h.hexdigest(),'bytes':length})
                elif op=='write':
                    f.send_json(b.begin(a))
                    while b.stage['received']<b.stage['length']:
                        kind,data=f.receive()
                        if kind!=2:raise P.ProtocolError('Expected write data')
                        f.send_json(b.chunk(data))
                    commit=f.receive_json()
                    if commit!={'commit':a.get('id')}:raise P.ProtocolError('Wrong commit identity')
                    f.send_json(b.commit())
                elif op=='exit':
                    f.send_json({'leaving':True});stopping=True;return
                elif op=='reboot':
                    if a.get('mode','normal')not in ('normal','recovery','download'):raise P.ProtocolError('Invalid reboot mode')
                    if config.get('fixture'):raise P.ProtocolError('Reboot disabled in fixture')
                    mode=a.get('mode','normal');f.send_json({'rebooting':mode});os.sync()
                    subprocess.run(['/usr/sbin/validloader-reboot',mode],check=True,timeout=10);return
                else:f.send_json(session.perform(op,a))
            except (OSError,ValueError,subprocess.SubprocessError) as error:
                # A failed stream cannot be resynchronized safely. Close it after
                # one error; the next authenticated connection can query status.
                f.send_json({'error':str(error)[:500]});raise
            finally:
                busy_marker.unlink(missing_ok=True)
    except (EOFError,OSError,ValueError,TimeoutError,subprocess.SubprocessError) as error:
        if f is not None:
            try:f.send_json({'error':str(error)[:500]})
            except Exception:pass
        print(json.dumps({'session_closed':type(error).__name__,'reason':str(error)[:500]}),flush=True)
    finally:
        if session:session.close()
        if channel:channel.close()
        else:raw.close()

def main():
    global active_network_raw
    p=argparse.ArgumentParser();p.add_argument('--config',type=Path,required=True);p.add_argument('--transport',choices=['bulk','usb-ecm']);a=p.parse_args();config=json.loads(a.config.read_text())
    if config.get('fixture'):raise SystemExit('Fixture only available to explicit test harness')
    os.umask(0o077)
    for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):signal.signal(sig,stop)
    transport=a.transport or config.get('transport','bulk')
    if transport=='usb-ecm':
        from pfm_network import USBNetworkListener
        listener=USBNetworkListener();Path(config['state']).mkdir(mode=0o700,parents=True,exist_ok=True)
        Path(config['state'],'network-ready').touch()
        try:
            while not stopping:
                try:raw=listener.accept(lambda:stopping)
                except InterruptedError:break
                active_network_raw=raw
                try:serve(raw,config)
                finally:active_network_raw=None
        finally:listener.close()
        return
    if transport!='bulk':raise SystemExit('Unknown PFM transport')
    from pfm_usb import FunctionFS
    ffs=FunctionFS('/dev/ffs-pfm');Path(config['state']).mkdir(mode=0o700,parents=True,exist_ok=True)
    Path(config['state'],'descriptors-ready').touch()
    previous=-1
    try:
        while not stopping:
            try:raw=ffs.accept(previous,lambda:stopping)
            except InterruptedError:break
            previous=raw.epoch;serve(raw,config)
    finally:ffs.close()
if __name__=='__main__':main()
