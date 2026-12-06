# SPDX-License-Identifier: GPL-2.0-only
"""Board-bound storage mounting and reboot/kexec state; no peer-supplied paths."""
import fcntl
import os
from pathlib import Path
import subprocess
from flash_package import ProtocolError, validate_manifest, digest
from flash_store import Store, atomic_json, read_json, sync_dir, health_guard
from pfm_backend import mmc_identity

MOUNT = Path('/mnt/validloader-userdata')
NODE = Path('/dev/mmcblk0p24')
START = 7178240
SECTORS = 23584768

class Runtime:
    def __init__(self, key=Path('/etc/validloader-pfm/package-signing.pub.pem')):
        self.key = key
        self.store = Store(MOUNT / 'nura', key)

    def identity(self):
        if b'samsung,on5xelte\0' not in Path('/proc/device-tree/compatible').read_bytes():
            raise ProtocolError('Wrong physical board')
        mmc_identity(NODE.name, NODE.stat())
        entry = Path('/sys/class/block') / NODE.name
        if int((entry / 'start').read_text()) != START or int((entry / 'size').read_text()) != SECTORS:
            raise ProtocolError('USERDATA geometry differs from qualified PIT')

    def mounted(self):
        for line in Path('/proc/self/mountinfo').read_text().splitlines():
            fields = line.split()
            if fields[4] == str(MOUNT):
                if fields[2] != (Path('/sys/class/block') / NODE.name / 'dev').read_text().strip():
                    raise ProtocolError('Foreign filesystem at USERDATA mountpoint')
                return fields[5].split(',')
        return None

    def mount(self, writable=False, erase=False):
        self.identity()
        if Path('/run/validloader/pfm-active').exists():
            raise ProtocolError('PFM owns storage')
        mode = self.mounted()
        if erase and not writable:
            raise ProtocolError('Formatting requires writable storage')
        if writable:
            health_guard()
        try:
            if writable:
                if mode:
                    self.detach()
                for node in ['/dev/mmcblk0', str(NODE)]:
                    subprocess.run(['blockdev', '--setrw', node], check=True, timeout=10)
            MOUNT.mkdir(mode=0o700, parents=True, exist_ok=True)
            if erase:
                subprocess.run(['mkfs.ext4', '-F', '-m', '0', '-L', 'NURA',
                                '-E', 'nodiscard,lazy_itable_init=0,lazy_journal_init=0', str(NODE)],
                               check=True, timeout=300)
            if not self.mounted():
                options = 'rw,nosuid,nodev' if writable else 'ro,noload,nosuid,nodev'
                subprocess.run(['mount', '-t', 'ext4', '-o', options, str(NODE), str(MOUNT)], check=True, timeout=30)
            if writable:
                self.store.acquire()
        except BaseException as error:
            if writable:
                try:
                    self.detach()
                except BaseException as cleanup:
                    error.add_note('Storage read-only cleanup failed: ' + str(cleanup))
            raise
        return self.store

    def detach(self):
        self.store.release()
        if self.mounted():
            subprocess.run(['umount', str(MOUNT)], check=True, timeout=30)
        errors = []
        for node in [str(NODE), '/dev/mmcblk0']:
            try:
                subprocess.run(['blockdev', '--setro', node], check=True, timeout=10)
            except subprocess.SubprocessError as error:
                errors.append(str(error))
        if errors:
            raise ProtocolError('Storage read-only cleanup failed: ' + '; '.join(errors))

    def installed(self):
        try:
            store = self.mount()
        except subprocess.CalledProcessError:
            return None
        return store.active()

    def check_previous_attempt(self):
        store = self.mount()
        if store.active() and read_json(store.root / 'state/boot-attempt.json') is not None:
            raise ProtocolError('Boot failed. Please flash Nura again.')

    def request_boot(self):
        store = self.mount(writable=True)
        active = store.active()
        if not active:
            raise ProtocolError('No installed Nura system')
        self.boot_inputs(store, active)
        atomic_json(store.root / 'state/boot-once.json', {'id': active['id']})
        self.detach()
        subprocess.run(['/usr/sbin/validloader-reboot', 'normal'], check=True, timeout=15)

    def consume_boot_once(self):
        store = self.mount()
        active = store.active()
        once = read_json(store.root / 'state/boot-once.json')
        if not active or once != {'id': active['id']}:
            return False
        store = self.mount(writable=True)
        (store.root / 'state/boot-once.json').unlink()
        sync_dir(store.root / 'state')
        return True

    def boot_inputs(self, store, active):
        from flash_package import valid_hash
        valid_hash(active['id'])
        root = store.root / 'system' / active['id']
        raw = (root / 'manifest.json').read_bytes()
        receipt = read_json(root / 'installed.json')
        m = validate_manifest(raw, (root / 'manifest.sig').read_bytes(), self.key,
                              bypass=bool(receipt and receipt.get('signature_bypassed')))
        if digest(raw) != active['id']:
            raise ProtocolError('Installed manifest identity mismatch')
        for name in ['kernel', 'initramfs', 'dtb']:
            h = __import__('hashlib').sha256()
            fd = os.open(root / (name + '.bin'), os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as f:
                while data := f.read(4 << 20):
                    h.update(data)
            if h.hexdigest() != m['components'][name]['sha256']:
                raise ProtocolError('Installed boot component digest mismatch')
        if not (root / 'rootfs.bin').is_file():
            raise ProtocolError('Installed rootfs is absent')
        return root

    def boot(self):
        store = self.mount()
        active = store.active()
        if not active:
            raise ProtocolError('No installed Nura system')
        if read_json(store.root / 'state/boot-attempt.json'):
            raise ProtocolError('Boot failed. Please flash Nura again.')
        root = self.boot_inputs(store, active)
        # Legacy kexec_load is required for an explicit target DTB.
        cmdline = 'console=null rootwait rw clk_ignore_unused pd_ignore_unused nura.build=' + active['id']
        subprocess.run(['/usr/sbin/kexec', '--kexec-syscall', '-l', str(root / 'kernel.bin'),
                        '--initrd=' + str(root / 'initramfs.bin'), '--dtb=' + str(root / 'dtb.bin'),
                        '--command-line=' + cmdline], check=True, timeout=60)
        store = self.mount(writable=True)
        atomic_json(store.root / 'state/boot-attempt.json', {'id': active['id'], 'pending': True})
        self.detach()
        # UI owns this final action after replying to a host command.
        Path('/run/validloader/kexec-ready').touch()

    def factory_reset(self):
        store = self.mount(writable=True)
        try:
            return store.factory_reset()
        finally:
            self.detach()
