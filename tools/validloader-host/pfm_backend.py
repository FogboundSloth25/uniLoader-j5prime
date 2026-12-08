# SPDX-License-Identifier: GPL-2.0-only
"""Storage backend opened only after key and programmer verification."""
import fcntl,hashlib,json,os,re,stat,subprocess,tempfile
from pathlib import Path
from pfm_protocol import ProtocolError,checked_region,MAX_DATA,sha
def mmc_identity(node,device_stat,sys_block=Path('/sys/class/block')):
    # Partitions past CONFIG_MMC_BLOCK_MINORS use extended major 259.
    # Trust the kernel's exact device number and parent, never a major allowlist.
    if not re.fullmatch(r'mmcblk0(?:p[1-9][0-9]*|boot[01])?',node):raise ProtocolError('Invalid MMC name')
    root=(sys_block/'mmcblk0').resolve(strict=True)
    entry=sys_block/node;real=entry.resolve(strict=True)
    if real!=root and real.parent!=root:raise ProtocolError('MMC node has wrong parent')
    if (root/'device/type').read_text().strip()!='MMC':raise ProtocolError('Not an eMMC card')
    major,minor=map(int,(entry/'dev').read_text().strip().split(':'))
    if not stat.S_ISBLK(device_stat.st_mode) or device_stat.st_rdev!=os.makedev(major,minor):raise ProtocolError('MMC node differs from sysfs identity')
    return major,minor

class Backend:
    def __init__(self,payload,manifest,config):
        self.config=config;self.root=Path(config['state']);self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.inventory={};self.stage=None;self.restore=[]
        self.fixture=config.get('fixture')
        if self.fixture:
            self.inventory={'fixture':{'path':str(Path(self.fixture).resolve()),'bytes':Path(self.fixture).stat().st_size,'name':'fixture','node':'fixture'}}
        else:
            if b'samsung,on5xelte\0' not in Path('/proc/device-tree/compatible').read_bytes():raise ProtocolError('Wrong physical board')
            labels=config.get('partition_labels',{})
            for p in Path('/sys/class/block').glob('mmcblk0*'):
                if not re.fullmatch(r'mmcblk0(?:p[0-9]+|boot[01])?',p.name):continue
                u=dict(x.split('=',1) for x in (p/'uevent').read_text().splitlines() if '=' in x)
                label=labels.get(p.name)
                if isinstance(label,dict):
                    if int((p/'start').read_text())!=label['start'] or int((p/'size').read_text())!=label['sectors']:raise ProtocolError('PIT geometry changed; refusing stale partition labels')
                    label=label['name']
                name=u.get('PARTNAME',label or p.name);dev=Path('/dev')/p.name
                st=dev.stat()
                mmc_identity(p.name,st)
                self.inventory[p.name]={'path':str(dev),'bytes':int((p/'size').read_text())*512,'name':name,'node':p.name}
        if not self.inventory:raise ProtocolError('No MMC device')
        fd,name=tempfile.mkstemp(prefix='programmer-',dir=self.root);self.programmer=Path(name)
        with os.fdopen(fd,'wb') as f:f.write(payload);f.flush();os.fsync(f.fileno())
        self.programmer.chmod(0o700)
    def list(self):return [{k:v for k,v in r.items() if k!='path'} for r in self.inventory.values()]
    def region(self,a):
        target=a.get('target');hits=[v for k,v in self.inventory.items() if target in (k,v['name'])]
        if len(hits)!=1:raise ProtocolError('Target absent or ambiguous')
        row=hits[0];off=a.get('offset',0);length=a.get('length',row['bytes']-off if type(off)is int else 0)
        checked_region(off,length,row['bytes'])
        if off%512 or length%512:raise ProtocolError('Offset and length must be multiples of 512')
        return row,off,length
    def run(self,op,row,off,length,data=None):
        prefix=self.config.get('programmer_prefix',[]) if self.fixture else []
        r=subprocess.run([*prefix,str(self.programmer),op,row['path'],str(off),str(length)],input=data,capture_output=True,timeout=180)
        if r.returncode:raise ProtocolError('Programmer failed: '+r.stderr.decode(errors='replace')[:240])
        if op=='read' and len(r.stdout)!=length:raise ProtocolError('Short programmer read')
        return r.stdout
    def read(self,row,off,length):return self.run('read',row,off,length)
    def digest(self,row,off,length):
        h=hashlib.sha256()
        for n in range(0,length,MAX_DATA):h.update(self.read(row,off+n,min(MAX_DATA,length-n)))
        return h.hexdigest()
    def receipt(self,value):
        p=self.root/'last-operation.json';t=p.with_suffix('.tmp');t.write_text(json.dumps(value,sort_keys=True)+'\n');t.chmod(0o600)
        with t.open('rb') as f:os.fsync(f.fileno())
        t.replace(p)
        fd=os.open(self.root,os.O_DIRECTORY);os.fsync(fd);os.close(fd)
    def status(self):
        p=self.root/'last-operation.json';return json.loads(p.read_text()) if p.exists() else {'state':'idle'}
    def unlock(self,row,permit=None,region=None):
        if self.fixture:return
        from wear_policy import card_identity,healthy,single_write_allowed
        card=card_identity()
        if not healthy(card):
            if permit is None or region is None:raise ProtocolError('eMMC health blocks automatic writes; signed single-write permit required.')
            single_write_allowed(permit,self.config['programmer_public_key'],card,Path('/proc/sys/kernel/random/boot_id').read_text().strip(),row,*region,self.root)
        # Refuse writing any mounted node of this card, including raw parent writes.
        card_nodes={f'{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}' for row in self.inventory.values() for st in [os.stat(row['path'])]}
        for line in Path('/proc/self/mountinfo').read_text().splitlines():
            if line.split()[2] in card_nodes:raise ProtocolError('MMC is mounted; write refused')
        for path in dict.fromkeys(['/dev/mmcblk0',row['path']]):
            fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC)
            try:
                old=bytearray(4);fcntl.ioctl(fd,0x125e,old,True)
                previous=int.from_bytes(old,'little')
                if previous:fcntl.ioctl(fd,0x125d,(0).to_bytes(4,'little'))
                self.restore.append((fd,previous))
            except BaseException:os.close(fd);raise
    def relock(self):
        errors=[]
        while self.restore:
            fd,old=self.restore.pop()
            try:fcntl.ioctl(fd,0x125d,old.to_bytes(4,'little'))
            except OSError as e:errors.append(str(e))
            finally:os.close(fd)
        if errors:raise ProtocolError('RO restoration failed: '+';'.join(errors))
    def begin(self,a):
        if self.stage:raise ProtocolError('Transfer already active')
        row,off,length=self.region(a);digest=a.get('sha256');job=a.get('id')
        if not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest) or not isinstance(job,str) or not re.fullmatch('[0-9a-f]{32}',job):raise ProtocolError('Invalid write identity/digest')
        last=self.status()
        consumed=self.root/'operations';consumed.mkdir(mode=0o700,exist_ok=True)
        if (consumed/job).exists() or last.get('id')==job:raise ProtocolError('Operation ID already consumed; use status, never replay write')
        # All writes are fully staged in bounded RAM in v1; no oversize fake support.
        limit=min(64*1024*1024,self.config.get('max_write_bytes',64*1024*1024))
        if length>limit:raise ProtocolError('Write exceeds bounded RAM transaction limit; split explicit sector ranges')
        with (consumed/job).open('x')as marker:marker.write(digest+'\n');marker.flush();os.fsync(marker.fileno())
        p=self.root/'incoming.bin';f=p.open('w+b');p.chmod(0o600)
        self.stage={'row':row,'offset':off,'length':length,'sha256':digest,'id':job,'received':0,'hash':hashlib.sha256(),'file':f,'path':p,'wear_permit':a.get('wear_permit')}
        return {'receiving':True,'id':job,'max_chunk':MAX_DATA,'length':length}
    def chunk(self,data):
        if not self.stage or not data or len(data)>MAX_DATA:raise ProtocolError('Unexpected data')
        s=self.stage
        if len(data)>s['length']-s['received']:raise ProtocolError('Excess write data')
        if s['file'].write(data)!=len(data):raise ProtocolError('Short staging write')
        s['hash'].update(data);s['received']+=len(data)
        return {'received':s['received']}
    def commit(self):
        if not self.stage:raise ProtocolError('No staged write')
        s=self.stage
        if s['received']!=s['length'] or s['hash'].hexdigest()!=s['sha256']:raise ProtocolError('Staged image hash/length mismatch')
        receipt={k:s[k] for k in ('id','offset','length','sha256')};receipt['target']=s['row']['node'];receipt['state']='prepared';self.receipt(receipt)
        try:
            self.unlock(s['row'],s['wear_permit'],(s['offset'],s['length'],s['sha256']));receipt['state']='writing';self.receipt(receipt)
            s['file'].flush();s['file'].seek(0)
            for n in range(0,s['length'],MAX_DATA):
                data=s['file'].read(min(MAX_DATA,s['length']-n));self.run('write',s['row'],s['offset']+n,len(data),data)
            receipt['state']='verifying';self.receipt(receipt)
            if self.digest(s['row'],s['offset'],s['length'])!=s['sha256']:raise ProtocolError('Independent readback mismatch')
            receipt['state']='verified';self.receipt(receipt)
        except BaseException as e:
            receipt['state']='failed-or-incomplete';receipt['error']=str(e);self.receipt(receipt);raise
        finally:
            self.relock();self.discard()
        return receipt
    def discard(self):
        if self.stage:
            self.stage['file'].close();self.stage['path'].unlink(missing_ok=True);self.stage=None
    def command(self,op,a):
        if op=='info':
            value={'board':'samsung,on5xelte','storage':'eMMC','max_write_bytes':min(64*1024*1024,self.config.get('max_write_bytes',64*1024*1024)),'hardware_attestation':False}
            if not self.fixture:
                from wear_policy import card_identity
                value['media']=card_identity();value['boot_id']=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
                value['uptime_seconds']=int(__import__('time').monotonic())
            return value
        if op=='partitions':return {'partitions':self.list()}
        if op=='status':return self.status()
        if op=='hash':
            row,off,length=self.region(a);return {'sha256':self.digest(row,off,length),'bytes':length}
        if op=='flush':return {'flushed':True} # Every native write fsyncs before return.
        raise ProtocolError('Operation requires streaming dispatcher')
    def close(self):
        try:self.relock()
        finally:self.discard();self.programmer.unlink(missing_ok=True)
