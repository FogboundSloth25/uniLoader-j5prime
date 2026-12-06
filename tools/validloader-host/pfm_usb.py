# SPDX-License-Identifier: GPL-2.0-only
"""Raw USB bulk streams; TLS framing lives above this module."""
import errno, fcntl, os, select, signal, struct, threading, time
from pathlib import Path
from pfm_protocol import ProtocolError
INTERFACE=(255,86,1)
def fragments(data):
    while data:
        n=min(len(data),16383)
        if n%64==0:n-=1
        yield data[:n];data=data[n:]
class HostUSB:
    def __init__(self,usb_path,timeout=15):
        import usb.core,usb.util
        p=Path('/sys/bus/usb/devices')/usb_path
        if not p.is_dir():raise ProtocolError('Selected physical USB path is absent')
        bus=int((p/'busnum').read_text());address=int((p/'devnum').read_text())
        node=Path(f'/dev/bus/usb/{bus:03d}/{address:03d}')
        if not os.access(node,os.R_OK|os.W_OK):raise PermissionError('No read/write access to '+str(node)+'. Install the narrowly matched 70-validloader-pfm.rules, then apply udev change to the selected device; cable reconnection is not required.')
        self.device=usb.core.find(bus=bus,address=address);self.util=usb.util;self.claimed=False
        if self.device is None:raise ProtocolError('Selected USB device disappeared')
        try:
            product=usb.util.get_string(self.device,self.device.iProduct)
            if product!='validloader PFM':raise ProtocolError('Selected USB device is not PFM')
            matches=[i for c in self.device for i in c if (i.bInterfaceClass,i.bInterfaceSubClass,i.bInterfaceProtocol)==INTERFACE]
            if len(matches)!=1:raise ProtocolError('Expected one PFM USB interface')
            interface=matches[0];self.number=interface.bInterfaceNumber
            endpoints=list(interface)
            inputs=[e for e in endpoints if e.bEndpointAddress&128]
            outputs=[e for e in endpoints if not e.bEndpointAddress&128]
            if len(inputs)!=1 or len(outputs)!=1:raise ProtocolError('Expected one USB bulk endpoint in each direction')
            self.input=inputs[0];self.output=outputs[0]
            if any(e.bmAttributes&3!=2 for e in endpoints):raise ProtocolError('PFM endpoints must use bulk transfers')
            usb.util.claim_interface(self.device,self.number);self.claimed=True
            # FunctionFS SET_INTERFACE disables/re-enables both endpoints,
            # cancelling old requests and resetting data toggles before START.
            # FIFO_FLUSH is a no-op on UDCs without a fifo_flush operation.
            self.device.set_interface_altsetting(interface=self.number,alternate_setting=interface.bAlternateSetting)
            self.device.ctrl_transfer(0x41,0x56,1,self.number,b"",timeout=2000)
        except BaseException:
            try:self.close()
            except OSError:pass
            raise
    def read(self,size,timeout):return bytes(self.input.read(size,timeout=max(1,int(timeout*1000))))
    def write_all(self,data,timeout):
        end=time.monotonic()+timeout
        for part in fragments(data):
            if time.monotonic()>=end:raise TimeoutError('USB write deadline')
            n=self.output.write(part,timeout=max(1,int((end-time.monotonic())*1000)))
            if n!=len(part):raise ProtocolError('Short USB write; session closed')
    def close(self):
        device=self.device
        if device is None:return
        self.device=None
        try:
            if self.claimed:self.util.release_interface(device,self.number)
        finally:self.util.dispose_resources(device)
class FunctionFS:
    def __init__(self,mountpoint):
        self.root=Path(mountpoint);self.ep0=os.open(self.root/'ep0',os.O_RDWR)
        def ds(packet):return struct.pack('<BBBBBBBBB',9,4,0,0,2,*INTERFACE,1)+struct.pack('<BBBBHB',7,5,1,2,packet,0)+struct.pack('<BBBBHB',7,5,130,2,packet,0)
        body=struct.pack('<II',3,3)+ds(64)+ds(512)
        data=struct.pack('<III',3,12+len(body),3)+body
        if os.write(self.ep0,data)!=len(data):raise ProtocolError('Short FunctionFS descriptors')
        body=struct.pack('<H',0x409)+b'PFM authenticated storage\0'
        data=struct.pack('<IIII',2,16+len(body),1,1)+body
        if os.write(self.ep0,data)!=len(data):raise ProtocolError('Short FunctionFS strings')
        self.rx=os.open(self.root/'ep1',os.O_RDONLY|os.O_NONBLOCK)
        self.tx=os.open(self.root/'ep2',os.O_WRONLY|os.O_NONBLOCK)
        self.enabled=False;self.started=False;self.active=None;self.epoch=0;self.condition=threading.Condition();self.closed=False
        self.io_pending=False;self.main_thread=threading.get_ident()
        self.old_alarm=signal.signal(signal.SIGALRM,self.interrupt_io)
        threading.Thread(target=self.events,daemon=True).start()
    def interrupt_io(self,signum,frame):
        if self.io_pending:raise TimeoutError('FunctionFS USB I/O deadline or session cancellation')
    def perform_io(self,method,fd,value,deadline):
        # FunctionFS synchronous requests can wait in the kernel despite
        # O_NONBLOCK. A main-thread signal interrupts that wait and dequeues
        # its USB request. The timer is NEVER armed during native storage IO.
        self.io_pending=True
        signal.setitimer(signal.ITIMER_REAL,max(.001,deadline-time.monotonic()))
        try:return method(fd,value)
        finally:
            signal.setitimer(signal.ITIMER_REAL,0);self.io_pending=False
    def events(self):
        try:
            while not self.closed:
                records=os.read(self.ep0,12*8)
                if not records:break
                if len(records)%12:raise ProtocolError('Truncated FunctionFS event')
                for at in range(0,len(records),12):
                    kind=records[at+8]
                    with self.condition:
                        if kind==2:self.enabled=True;self.started=False
                        elif kind in (1,3):self.enabled=False;self.started=False;self.epoch+=1
                        elif kind==4:
                            request_type,request,value,index,length=struct.unpack_from('<BBHHH',records,at)
                            if request_type==0x41 and request==0x56 and value==1 and length==0 and self.enabled:
                                # Invalidate the prior stream, wait for its cleanup,
                                # and drain stale FIFOs BEFORE acknowledging START.
                                # Otherwise the host ClientHello races the drain.
                                self.epoch+=1;self.started=False;self.condition.notify_all()
                                if self.io_pending:signal.pthread_kill(self.main_thread,signal.SIGALRM)
                                deadline=time.monotonic()+1.5
                                while self.active is not None and not self.active.closed and time.monotonic()<deadline:self.condition.wait(.05)
                                if self.active is not None and not self.active.closed:
                                    try:os.write(self.ep0,b'') # stall OUT request
                                    except OSError:pass
                                    continue
                                for fd in (self.rx,self.tx):
                                    try:fcntl.ioctl(fd,0x6702)
                                    except OSError as error:
                                        if error.errno not in (errno.EOPNOTSUPP,errno.ENOTTY):raise
                                os.read(self.ep0,0)
                                self.started=True;self.condition.notify_all();continue
                            # Stall unsupported setup requests with reverse-direction IO.
                            try:
                                if records[at]&128:os.read(self.ep0,0)
                                else:os.write(self.ep0,b'')
                            except OSError:pass
                        self.condition.notify_all()
        except OSError:pass
        finally:
            with self.condition:self.closed=True;self.condition.notify_all()
    def accept(self,previous=-1,stop=lambda:False):
        with self.condition:
            while not self.closed and not stop() and (not self.enabled or not self.started or self.epoch==previous):self.condition.wait(1)
            if stop():raise InterruptedError('PFM stop requested')
            if self.closed:raise EOFError('FunctionFS closed')
            self.active=EndpointStream(self,self.epoch)
            return self.active
    def close(self):
        self.closed=True
        signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,self.old_alarm)
        for fd in (self.rx,self.tx,self.ep0):os.close(fd)
class EndpointStream:
    def __init__(self,owner,epoch):self.owner=owner;self.epoch=epoch;self.closed=False
    def ready(self,fd,write,deadline):
        while True:
            if self.closed or self.owner.closed or not self.owner.enabled or self.epoch!=self.owner.epoch:raise EOFError('USB session disconnected')
            left=deadline-time.monotonic()
            if left<=0:raise TimeoutError('PFM endpoint timeout')
            r,w,_=select.select([] if write else [fd],[fd] if write else [],[],min(.2,left))
            if r or w:return
    def read(self,size,timeout):
        end=time.monotonic()+timeout
        while True:
            self.ready(self.owner.rx,False,end)
            try:return self.owner.perform_io(os.read,self.owner.rx,size,end)
            except BlockingIOError:pass
    def write_all(self,data,timeout):
        end=time.monotonic()+timeout
        for part in fragments(data):
            while True:
                self.ready(self.owner.tx,True,end)
                try:
                    n=self.owner.perform_io(os.write,self.owner.tx,part,end)
                    if n!=len(part):raise ProtocolError('Short endpoint write')
                    break
                except BlockingIOError:pass
    def close(self):
        with self.owner.condition:
            self.closed=True;self.owner.condition.notify_all()
