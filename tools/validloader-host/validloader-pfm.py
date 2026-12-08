#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Authenticated validloader PFM: inspect/read/write eMMC without ADB."""
import argparse,hashlib,json,os,secrets,ssl,sys,tempfile
from pathlib import Path
import pfm_protocol as P
import pfm_tls as T
from pfm_usb import HostUSB

def programmer_path(value,prompt=input,interactive=None):
    if value:return Path(value).expanduser().resolve(strict=True)
    if interactive is None:interactive=sys.stdin.isatty()
    if not interactive:raise P.ProtocolError('Programmer not specified. Use --programmer /path/programmer.bin in noninteractive mode.')
    while True:
        answer=prompt('Путь к подписанному programmer.bin (пусто — отмена): ').strip()
        if not answer:raise P.ProtocolError('Операция отменена')
        try:
            path=Path(answer).expanduser().resolve(strict=True)
            if not path.is_file():raise ValueError('не файл')
            return path
        except (OSError,ValueError)as error:print('Не удалось открыть программатор: '+str(error),file=sys.stderr)
class Client:
    def __init__(self,raw,config,programmer):
        self.channel=T.TLSChannel(raw,T.client_context(config['ca']),expected_peer=config['device_fingerprint'],timeout=120)
        try:
            self.channel.handshake();self.f=P.Frames(self.channel);challenge=self.reply()
            if challenge.get('device_identity')!=self.channel.peer_identity() or challenge.get('board')!=P.BOARD:raise P.ProtocolError('Wrong challenge identity')
            self.f.send_json(P.auth_reply(challenge,programmer,config['client_key']))
            if self.reply()!={'authorized':True}:raise P.ProtocolError('Authorization failed')
            self.f.send_json({'programmer_bytes':len(programmer)})
            for at in range(0,len(programmer),P.MAX_DATA):self.f.send(2,programmer[at:at+P.MAX_DATA])
            if self.reply()!={'ready':True}:raise P.ProtocolError('Programmer failed')
        except BaseException:self.channel.close();raise
    def reply(self):
        value=self.f.receive_json()
        if 'error'in value:raise P.ProtocolError(value['error'])
        return value
    def call(self,op,**arguments):self.f.send_json({'op':op,'arguments':arguments});return self.reply()
    def read(self,a,destination):
        if destination.exists():raise P.ProtocolError('Output exists; refusing overwrite')
        self.f.send_json({'op':'read','arguments':a});header=self.reply();length=header['bytes'];h=hashlib.sha256();done=0
        temporary=destination.with_name(destination.name+'.partial-'+secrets.token_hex(4))
        # Exclusive creation preserves an interrupted dump as a clearly partial file.
        with temporary.open('xb') as stream:
            os.chmod(temporary,0o600)
            while done<length:
                kind,data=self.f.receive()
                if kind!=2 or not data or len(data)>length-done:raise P.ProtocolError('Invalid read stream')
                if stream.write(data)!=len(data):raise P.ProtocolError('Short host file write')
                h.update(data);done+=len(data)
            stream.flush();os.fsync(stream.fileno())
        result=self.reply()
        if result!={'sha256':h.hexdigest(),'bytes':length}:raise P.ProtocolError('Dump integrity check failed')
        # link, rather than rename, refuses a concurrent destination creation.
        os.link(temporary,destination);temporary.unlink();return result
    def write(self,a,source,receipt):
        if receipt.exists():raise P.ProtocolError('Receipt exists; inspect status before another write')
        with source.open('rb')as stream:
            before=os.fstat(stream.fileno());length=before.st_size
            if not length or length%512:raise P.ProtocolError('Input length must be a nonzero multiple of 512; pad the image explicitly if needed')
            h=hashlib.sha256()
            while data:=stream.read(P.MAX_DATA):h.update(data)
            digest=h.hexdigest();job=secrets.token_hex(16)
            request={**a,'length':length,'sha256':digest,'id':job}
            receipt.parent.mkdir(parents=True,exist_ok=True)
            with receipt.open('x')as f:os.chmod(receipt,0o600);json.dump({'state':'intent','arguments':request},f);f.flush();os.fsync(f.fileno())
            self.f.send_json({'op':'write','arguments':request});self.reply();stream.seek(0);done=0
            while data:=stream.read(P.MAX_DATA):
                self.f.send(2,data);done+=len(data)
                if self.reply()!={'received':done}:raise P.ProtocolError('Wrong transfer acknowledgement')
            after=os.fstat(stream.fileno())
            if (after.st_size,after.st_mtime_ns,after.st_ino)!=(before.st_size,before.st_mtime_ns,before.st_ino):raise P.ProtocolError('Input changed during upload; commit refused')
            self.f.send_json({'commit':job});result=self.reply()
            if result.get('id')!=job or result.get('state')!='verified' or result.get('sha256')!=digest:raise P.ProtocolError('Write not verified; inspect status')
            with receipt.open('w')as f:json.dump(result,f,indent=2);f.flush();os.fsync(f.fileno())
            return result
    def write_image(self,a,source,receipt,pad=False):
        # Whole-eMMC files are streamed as independently checked RAM transactions.
        # A batch is deliberately not advertised as atomic or auto-resumable.
        if receipt.exists():raise P.ProtocolError('Receipt exists; inspect status before retry')
        limit=self.call('info')['max_write_bytes']
        total=source.stat().st_size
        if not total:raise P.ProtocolError('Empty image')
        if a.get('wear_permit') and (total+511)//512*512>limit:raise P.ProtocolError('One media permit cannot authorize a batch of writes')
        if total%512 and not pad:raise P.ProtocolError('Image is not sector-aligned; use --pad-to-sector for explicit zero padding')
        partitions=self.call('partitions')['partitions'];hits=[r for r in partitions if a['target']in (r['node'],r['name'])]
        if len(hits)!=1:raise P.ProtocolError('Target absent or ambiguous')
        P.checked_region(a.get('offset',0),(total+511)//512*512,hits[0]['bytes'])
        if total<=limit and total%512==0:return self.write(a,source,receipt)
        receipt.parent.mkdir(parents=True,exist_ok=True)
        state={'state':'batch-intent','target':a['target'],'offset':a.get('offset',0),'input_bytes':total,'padded_bytes':(total+511)//512*512,'verified_bytes':0,'transactions':[]}
        def save():
            tmp=receipt.with_name(receipt.name+'.tmp');tmp.write_text(json.dumps(state,indent=2)+'\n');tmp.chmod(0o600)
            with tmp.open('rb')as f:os.fsync(f.fileno())
            tmp.replace(receipt)
        # Reserve without replacing an existing batch or its recorded transactions.
        with receipt.open('x')as f:os.chmod(receipt,0o600);f.write('{}');f.flush();os.fsync(f.fileno())
        directory=receipt.with_name(receipt.name+'.parts');directory.mkdir(mode=0o700)
        save()
        with source.open('rb')as stream,tempfile.TemporaryDirectory(prefix='pfm-chunk-')as tmp:
            initial=os.fstat(stream.fileno());done=0
            while done<total:
                part=Path(tmp)/'chunk.img';data=stream.read(min(limit,total-done))
                if not data:raise P.ProtocolError('Short input image')
                part.write_bytes(data+bytes(-len(data)%512));part.chmod(0o600)
                result=self.write({**a,'offset':a.get('offset',0)+done},part,directory/(str(len(state['transactions']))+'.json'))
                state['transactions'].append(result);state['verified_bytes']+=len(data)+(-len(data)%512);done+=len(data);save()
                print('PFM: verified '+str(done)+' / '+str(total)+' input bytes',file=sys.stderr)
            after=os.fstat(stream.fileno())
            if (initial.st_size,initial.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise P.ProtocolError('Source changed during batch; inspect receipts')
        state['state']='verified';save();return state
    def close(self):self.channel.close()
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--config',type=Path,default=Path(__file__).resolve().with_name('pfm-connection.json'));p.add_argument('--programmer',type=Path);p.add_argument('--usb-path');p.add_argument('--transport',choices=['auto','bulk','usb-ecm']);p.add_argument('--yes',action='store_true',help='Explicitly authorize the selected write/reboot without a prompt')
    sub=p.add_subparsers(dest='command',required=True)
    for op in ('info','partitions','status','flush','exit'):sub.add_parser(op)
    for op in ('read','write','hash','verify'):
        s=sub.add_parser(op);s.add_argument('--partition','--device',dest='target',required=True);s.add_argument('--offset',type=lambda x:int(x,0),default=0)
        if op in ('read','hash'):s.add_argument('--length',type=lambda x:int(x,0))
        if op=='read':s.add_argument('--out',type=Path,required=True)
        if op in ('write','verify'):s.add_argument('--input',type=Path,required=True)
        if op=='write':
            s.add_argument('--receipt',type=Path,required=True)
            s.add_argument('--pad-to-sector',action='store_true',help='Explicitly pad the final sector with zeros')
            s.add_argument('--wear-permit',type=Path,help='Owner-signed single transaction permit for the exact worn card, boot and image')
    s=sub.add_parser('reboot');s.add_argument('mode',choices=['normal','recovery','download'],default='normal',nargs='?')
    a=p.parse_args();os.umask(0o077)
    # Prompt before USB operations, including before an absent connection config.
    prog=programmer_path(a.programmer);blob=prog.read_bytes()
    config=json.loads(a.config.read_text());P.unpack_programmer(blob,config['programmer_public_key'])
    if a.command in ('write','reboot')and not a.yes:
        target=getattr(a,'target',getattr(a,'mode',''))
        if not sys.stdin.isatty()or input('Для '+a.command+' введите '+target+': ').strip()!=target:raise P.ProtocolError('Operation not confirmed; use --yes only for an explicitly authorized operation')
    transport=a.transport or config.get('transport','auto')
    if transport=='auto':
        from pfm_network import detect_transport
        transport=detect_transport(a.usb_path or config['usb_path'])
    print('PFM transport: '+transport,file=sys.stderr)
    if transport=='usb-ecm':
        from pfm_network import HostUSBNetwork
        raw=HostUSBNetwork(a.usb_path or config['usb_path'])
    elif transport=='bulk':raw=HostUSB(a.usb_path or config['usb_path'])
    else:raise P.ProtocolError('Unknown configured PFM transport')
    client=None
    try:
        client=Client(raw,config,blob);op=a.command
        if op in ('read','write','hash','verify'):
            arguments={'target':a.target,'offset':a.offset}
            if op=='write'and a.wear_permit:arguments['wear_permit']=P.decode_json(a.wear_permit.read_bytes())
            if getattr(a,'length',None)is not None:arguments['length']=a.length
            if op=='read':result=client.read(arguments,a.out)
            elif op=='write':result=client.write_image(arguments,a.input,a.receipt,a.pad_to_sector)
            elif op=='verify':
                h=hashlib.sha256();length=0
                with a.input.open('rb')as f:
                    while data:=f.read(P.MAX_DATA):h.update(data);length+=len(data)
                result=client.call('hash',**arguments,length=length)
                if result.get('sha256')!=h.hexdigest():raise P.ProtocolError('Verification mismatch')
                result['verified']=True
            else:result=client.call('hash',**arguments)
        else:result=client.call(op,**({'mode':a.mode}if op=='reboot'else {}))
        print(json.dumps(result,ensure_ascii=False,indent=2))
    finally:
        if client:client.close()
        else:raw.close()
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,EOFError,TimeoutError,KeyboardInterrupt)as error:print('PFM: '+str(error),file=sys.stderr);sys.exit(1)
