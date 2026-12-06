# SPDX-License-Identifier: GPL-2.0-only
"""PFM byte stream on the board's dedicated USB ECM /30, still requiring TLS."""
import fcntl,socket,struct
from pathlib import Path
from pfm_protocol import ProtocolError

HOST='172.31.57.1'
DEVICE='172.31.57.2'
PORT=45873
INTERFACE='vldusb0'

class SocketStream:
    def __init__(self,sock):self.s=sock
    def read(self,size,timeout):self.s.settimeout(timeout);return self.s.recv(size)
    def write_all(self,data,timeout):self.s.settimeout(timeout);self.s.sendall(data)
    def close(self):self.s.close()

def physical_interfaces(usb_path,sysroot):
    # A USB path is a connector selector, never a path or glob from the peer.
    import re
    if not re.fullmatch(r'[0-9]+-[0-9]+(?:\.[0-9]+)*',usb_path):raise ProtocolError('Invalid physical USB path')
    root=sysroot/usb_path
    if not root.is_dir():raise ProtocolError('Selected physical USB path is absent')
    product=(root/'product').read_text().strip()
    if product!='validloader PFM':raise ProtocolError('Selected USB device is not PFM')
    names={entry.name for entry in sysroot.glob(usb_path+':*/net/*')}
    if len(names)>1:raise ProtocolError('Expected one network interface on the selected PFM USB connector')
    return names

def detect_transport(usb_path,sysroot=Path('/sys/bus/usb/devices')):
    return 'usb-ecm' if physical_interfaces(usb_path,sysroot) else 'bulk'

def physical_netdev(usb_path,sysroot=Path('/sys/bus/usb/devices')):
    names=physical_interfaces(usb_path,sysroot)
    if not names:raise ProtocolError('Expected one network interface on the selected PFM USB connector')
    name=names.pop()
    if not 0<len(name.encode())<16:raise ProtocolError('Invalid USB network interface name')
    return name

class HostUSBNetwork(SocketStream):
    def __init__(self,usb_path,timeout=15):
        name=physical_netdev(usb_path)
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM)as probe:
            address=fcntl.ioctl(probe.fileno(),0x8915,struct.pack('256s',name.encode()))[20:24]
        if address!=socket.inet_aton(HOST):raise ProtocolError('Assign '+HOST+'/30 to '+name+' before using USB PFM')
        # Bind the existing dedicated /30 address; no DNS, routes or LAN listener.
        sock=socket.create_connection((DEVICE,PORT),timeout,source_address=(HOST,0))
        try:sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        except BaseException:sock.close();raise
        super().__init__(sock)

class USBNetworkListener:
    def __init__(self):
        self.s=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        try:
            self.s.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,INTERFACE.encode()+b'\0')
            self.s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            self.s.bind((DEVICE,PORT));self.s.listen(1);self.s.settimeout(.2)
        except BaseException:self.s.close();raise
    def accept(self,stop=lambda:False):
        while not stop():
            try:sock,peer=self.s.accept()
            except socket.timeout:continue
            if peer[0]!=HOST:sock.close();continue
            sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            return SocketStream(sock)
        raise InterruptedError('PFM stop requested')
    def close(self):self.s.close()
