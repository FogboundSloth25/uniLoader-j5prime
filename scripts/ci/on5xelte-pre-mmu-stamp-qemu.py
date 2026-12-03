#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Observe real QEMU memory/registers, never infer stamp success from silence."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import socket
import struct
import subprocess
import tempfile
import time


def expected_pixels(spec):
    result = bytearray(spec['stride'] * spec['height'])
    for key in ('outer', 'inner'):
        rect = spec[key]
        row = struct.pack('<I', rect['color']) * rect['width']
        for y in range(rect['y'], rect['y'] + rect['height']):
            start = y * spec['stride'] + rect['x'] * 4
            result[start:start + len(row)] = row
    for i, char in enumerate(spec['text']):
        for y, bits in enumerate(spec['glyphs'][char]):
            for x in range(8):
                color = spec['foreground'] if bits & (0x80 >> x) else spec['background']
                for dy in range(spec['scale_y']):
                    for dx in range(spec['scale_x']):
                        py = spec['text_y'] + y * spec['scale_y'] + dy
                        px = spec['text_x'] + (i * 8 + x) * spec['scale_x'] + dx
                        struct.pack_into('<I', result, py * spec['stride'] + px * 4, color)
    return bytes(result)


class QMP:
    def __init__(self, path):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(8)
        self.socket.connect(str(path))
        self.stream = self.socket.makefile('rwb', buffering=0)
        assert 'QMP' in json.loads(self.stream.readline())
        self.sequence = 0
        self.transcript = []
        self.call('qmp_capabilities')

    def call(self, command, arguments=None):
        self.sequence += 1
        request = {'execute': command, 'id': self.sequence}
        if arguments is not None:
            request['arguments'] = arguments
        self.transcript.append({'request': request})
        self.stream.write(json.dumps(request).encode() + b'\n')
        while True:
            line = self.stream.readline()
            if not line:
                raise RuntimeError('QMP EOF before required response')
            response = json.loads(line)
            self.transcript.append({'response': response})
            if response.get('id') == self.sequence:
                if 'error' in response:
                    raise RuntimeError(response)
                return response['return']

    def close(self):
        self.stream.close()
        self.socket.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--loader', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--spec', type=Path, required=True)
    parser.add_argument('--layout', type=Path, required=True)
    parser.add_argument('--expect', choices=['init', 'stamp'], required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    spec = json.loads(args.spec.read_text())
    layout = json.loads(args.layout.read_text())
    expected = expected_pixels(spec)
    (out / 'expected-framebuffer.bin').write_bytes(expected)
    history = []
    qmp = None
    passed = False
    registers = ''
    final = b''
    with tempfile.TemporaryDirectory(prefix='on5xelte-qmp-') as tmp:
        sock = Path(tmp) / 'qmp.sock'
        command = ['qemu-system-aarch64', '-machine', 'virt,gic-version=2',
                   '-cpu', 'cortex-a53', '-smp', '1', '-m', '1024M',
                   '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
                   '-nic', 'none', '-no-reboot', '-S', '-qmp',
                   f'unix:{sock},server=on,wait=off', '-kernel', str(args.loader.resolve())]
        (out / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
        with (out / 'console.txt').open('wb') as console:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=console,
                                       stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 12
                while not sock.exists():
                    if process.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError('QEMU monitor failed to start')
                    time.sleep(0.05)
                qmp = QMP(sock)
                qmp.call('pmemsave', {'val': spec['framebuffer_base'],
                                    'size': len(expected), 'filename': str(out / 'before.bin')})
                assert (out / 'before.bin').read_bytes() == bytes(len(expected))
                qmp.call('cont')
                deadline = time.monotonic() + 35
                while time.monotonic() < deadline:
                    time.sleep(0.3)
                    if process.poll() is not None:
                        raise RuntimeError('QEMU exited before observation')
                    text = (out / 'console.txt').read_text(errors='replace')
                    if 'BRANCH NEXT' in text:
                        assert 'welcome to validloader' in text
                        assert "because bootloader shouldn't be complicated." in text
                    if 'EARLY EL1 EXCEPTION' in text or 'Kernel panic' in text:
                        raise RuntimeError('Unexpected exception/panic in fixture')
                    if args.expect == 'init' and not all(s in text for s in (
                            'ON5XELTE ALPINE INIT REACHED', 'Alpine release: 3.24.4',
                            '7.4.0-rc5-on5xelte-smoke')):
                        continue
                    qmp.call('stop')
                    registers = qmp.call('human-monitor-command', {'command-line': 'info registers'})
                    (out / 'registers.txt').write_text(registers)
                    qmp.call('pmemsave', {'val': spec['framebuffer_base'],
                                        'size': len(expected), 'filename': str(out / 'after.bin')})
                    final = (out / 'after.bin').read_bytes()
                    match = re.search(r'\bPC=([0-9a-fA-F]+)', registers)
                    assert match, 'No CPU PC in actual monitor response'
                    pc = int(match[1], 16)
                    history.append({'PC': hex(pc), 'framebuffer_sha256': hashlib.sha256(final).hexdigest()})
                    if args.expect == 'init':
                        assert '7.4.0-rc5-on5xelte-smoke' in text and 'Alpine release: 3.24.4' in text
                        assert final == bytes(len(expected)), 'Probe-disabled fixture changed reserved framebuffer'
                        passed = True
                        break
                    if pc in (layout['hold_physical'], layout['hold_physical'] + 4):
                        assert final == expected, 'Held probe produced incorrect framebuffer bytes'
                        assert 'ON5XELTE ALPINE INIT REACHED' not in text
                        dt = re.search(r'BRANCH NEXT Image=50000000 FDT=([0-9a-f]+):([0-9a-f]+)', text)
                        assert dt, 'No pre-branch FDT observation'
                        regs = {int(k): int(v, 16) for k, v in re.findall(r'X(\d{2})=([0-9a-fA-F]+)', registers)}
                        fdt = int(dt[1], 16) << 32 | int(dt[2], 16)
                        assert regs[0] == layout['expected_prepared_sctlr'], 'Prepared SCTLR x0 changed'
                        assert regs[19] == 0 and regs[20] == layout['expected_EL1_boot_mode']
                        assert regs[21] == fdt, 'Live FDT x21 changed'
                        assert regs[4] & 0x1005 == 0, 'Actual MMU/data/instruction cache unexpectedly enabled'
                        assert regs[7] == 4 and regs[5] != 0 and regs[6] != 0
                        pstate = re.search(r'PSTATE=([0-9a-fA-F]+)', registers)
                        assert pstate and int(pstate[1], 16) & 0x3cf == 0x3c5, 'Expected DAIF-masked EL1h'
                        qmp.call('pmemsave', {'val': layout['boot_args_physical'], 'size': 32,
                                            'filename': str(out / 'boot-args.bin')})
                        args_bytes = (out / 'boot-args.bin').read_bytes()
                        assert struct.unpack('<4Q', args_bytes) == (fdt, 0, 0, 0)
                        (out / 'register-contract.json').write_text(json.dumps({
                            'prepared_SCTLR_x0': hex(regs[0]), 'actual_SCTLR_x4': hex(regs[4]),
                            'TCR_x5': hex(regs[5]), 'MAIR_x6': hex(regs[6]),
                            'CurrentEL_x7': regs[7], 'entry_MMU_x19': regs[19],
                            'boot_mode_x20': hex(regs[20]), 'FDT_x21': hex(regs[21]),
                            'saved_boot_args': [hex(v) for v in struct.unpack('<4Q', args_bytes)]
                        }, indent=2) + '\n')
                        passed = True
                        break
                    qmp.call('cont')
                if not passed:
                    raise RuntimeError('Required PC/framebuffer/init observation timed out')
            finally:
                if qmp:
                    (out / 'qmp-transcript.json').write_text(json.dumps(qmp.transcript, indent=2) + '\n')
                    qmp.close()
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                result = {'result': 'PASS' if passed else 'FAIL', 'expectation': args.expect,
                          'snapshots': history, 'qemu_exit': process.returncode,
                          'termination': 'explicitly terminated only this owned QEMU after observation',
                          'boundary': 'Post-CPU-setup RAM/PC/live registers/boot_args observed; no Samsung scanout emulated'}
                (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
