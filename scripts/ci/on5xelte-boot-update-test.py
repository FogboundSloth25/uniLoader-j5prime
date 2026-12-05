#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Host updater state machine fixtures; no hardware/storage emulation claim."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('boot_update', ROOT/'scripts/on5xelte-linux-boot-update.py')
U = importlib.util.module_from_spec(spec)
spec.loader.exec_module(U)
LIVE = (b'KERNEL=7.4.0-rc5-on5xelte-usbssh+\n'
        b'BOOT_ID=26a1694e-39e7-4e43-a56e-1ec63406614d\n'
        b'KERNEL_NOTES_SHA256=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n'
        b'BOARD=samsung,on5xelte,samsung,exynos7570,\n'
        b'NODE=mmcblk0p10\nSTART=124928\nSECTORS=65536\nDEV=179:10\n'
        b'PARENT=/sys/devices/platform/13540000.mmc/mmc_host/mmc0/mmc0:0001/block/mmcblk0/mmcblk0p10\nMATCHES=1\n')
QUALIFIED = {'target':'SM-G570F/on5xelte', 'storage_read_qualification':'PASS',
             'kernel_release':'7.4.0-rc5-on5xelte-usbssh+', 'BOOT_start_sectors':124928,
             'kernel_notes_sha256':'a'*64,
             'BOOT_bytes':U.PARTITION_BYTES, 'repeated_direct_and_buffered_reads':'PASS'}


class MockSSH:
    def __init__(self, current, failure=None, probe=LIVE):
        self.disk = current + b'\xa5'*(U.PARTITION_BYTES-len(current))
        self.staged = None
        self.failure = failure
        self.probe = probe
        self.commands = []
        self.writes = 0

    def run(self, script, data=None, timeout=60):
        self.commands.append(script)
        if script == U.PROBE:
            return self.probe
        if data is not None:
            self.staged = data
            return b''
        if 'of=/dev/mmcblk0p10' in script:
            self.writes += 1
            self.disk = self.staged + self.disk[len(self.staged):]
            if self.failure == 'disconnect':
                raise RuntimeError('Simulated disconnect after write intent')
            if self.failure == 'prefix':
                self.disk = b'?' + self.disk[1:]
            if self.failure == 'tail':
                self.disk = self.disk[:-1] + b'?'
            return b''
        if 'dd if=/dev/mmcblk0p10' in script:
            return self.disk
        return b''


class UpdateTests(unittest.TestCase):
    def test_probe_rejects_absent_and_wrong_storage(self):
        for raw in [LIVE.replace(b'MATCHES=1', b'MATCHES=2'),
                    LIVE.replace(b'START=124928', b'START=0'),
                    LIVE.replace(b'13540000.', b'13560000.'),
                    LIVE.replace(b'samsung,on5xelte,', b'samsung,j4lte,'),
                    LIVE.split(b'NODE=')[0]+b'STORAGE=absent\n']:
            with self.assertRaises(ValueError):
                U.validate_probe(raw)

    def test_mounted_guard_exits_actual_posix_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'mountinfo'
            p.write_text('1 2 179:10 / /boot rw - ext4 /dev/mmcblk0p10 rw\n')
            r = subprocess.run(['sh','-c','set -eu; '+U.mount_guard('179:10', str(p))+'echo REACHED'], capture_output=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn(b'REACHED', r.stdout)
            p.write_text('1 2 179:11 / /elsewhere rw - ext4 /dev/mmcblk0p11 rw\n')
            r = subprocess.run(['sh','-c','set -eu; '+U.mount_guard('179:10', str(p))+'echo REACHED'], capture_output=True)
            self.assertEqual(r.returncode, 0)
            self.assertIn(b'REACHED', r.stdout)
            p.unlink()
            r = subprocess.run(['sh','-c','set -eu; '+U.mount_guard('179:10', str(p))+'echo REACHED'], capture_output=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn(b'REACHED', r.stdout)

    def test_qualification_and_current_hash_block_writes(self):
        for qualification, selected in [({}, b'ANDROID!old'), (QUALIFIED, b'wrong')]:
            t = MockSSH(b'ANDROID!old')
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(ValueError):
                    U.update(t, b'ANDROID!new', selected, {}, qualification, Path(tmp)/'state')
                self.assertEqual(t.writes, 0)
                self.assertIsNone(t.staged)

    def test_success_backups_full_partition_and_preserves_tail(self):
        t = MockSSH(b'ANDROID!old')
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)/'state'
            r = U.update(t, b'ANDROID!new-and-longer', b'ANDROID!old', {}, QUALIFIED, state)
            self.assertEqual(r['result'], 'PASS')
            self.assertEqual(t.writes, 1)
            self.assertEqual((state/'BOOT-before.img').stat().st_size, U.PARTITION_BYTES)
            self.assertTrue(json.loads((state/'result.json').read_text())['outside_candidate_preserved'])
            self.assertFalse(any('reboot' in c for c in t.commands))
            with self.assertRaises(FileExistsError):
                U.update(t, b'ANDROID!new', b'ANDROID!old', {}, QUALIFIED, state)
            self.assertEqual(t.writes, 1)

    def test_uncertain_write_and_bad_readback_never_retry_or_reboot(self):
        for failure in ['disconnect','prefix','tail']:
            t = MockSSH(b'ANDROID!old', failure=failure)
            with tempfile.TemporaryDirectory() as tmp:
                state = Path(tmp)/'state'
                with self.assertRaises((RuntimeError,ValueError)):
                    U.update(t, b'ANDROID!new', b'ANDROID!old', {}, QUALIFIED, state)
                self.assertEqual(t.writes, 1)
                self.assertTrue((state/'write-intent.json').exists())
                self.assertFalse((state/'result.json').exists())
                self.assertFalse(any('reboot' in c or 'rmdir ' in c for c in t.commands))

    def test_candidate_manifest_and_size_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'boot.img'; p.write_bytes(b'ANDROID!new')
            v = p.with_suffix('.json')
            proof = {'target':'SM-G570F/on5xelte','write_scope':['BOOT'], 'BOOT_bytes':p.stat().st_size,'BOOT_sha256':U.digest(p.read_bytes())}
            v.write_text(json.dumps(proof)); self.assertEqual(U.package(p,v)[0], p.read_bytes())
            proof['write_scope']=['RECOVERY']; v.write_text(json.dumps(proof))
            with self.assertRaises(ValueError): U.package(p,v)


if __name__ == '__main__':
    unittest.main()
