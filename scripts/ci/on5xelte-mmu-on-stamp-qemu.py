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



def validate_loader_inputs(args, out):
    root = out.parent.parent
    raw = args.loader.read_bytes()
    symbols = {}
    for line in (out / 'loader-symbols.txt').read_text().splitlines():
        words = line.split()
        if len(words) == 3:
            symbols[words[2]] = int(words[0], 16)
    production = args.incoming_cache == '0'
    text_base = 0x47000000 if production else 0x44000000
    offset = 0x80000 if production else 0
    assert symbols['_image_start'] == text_base and raw[56:60] == b'ARM\x64'
    assert struct.unpack_from('<Q', raw, 8)[0] == offset
    config = (out / 'loader.config').read_text()
    assert ('CONFIG_ARM64_HANDOFF_TEST_DCACHE=y' in config) != production
    files = {'kernel': root / ('qemu/probe-disabled-Image' if args.expect == 'init' else 'kernel-input/Image'),
             'ramdisk': root / 'kernel-input/initramfs.cpio.gz', 'dtb': root / 'qemu/virt.dtb'}
    payloads = {}
    for name, path in files.items():
        b = path.read_bytes(); at = symbols[name] - text_base
        assert at >= 0 and raw[at:at + len(b)] == b
        payloads[name] = {'bytes': len(b), 'sha256': hashlib.sha256(b).hexdigest(), 'offset': at}
    (out / 'fixture-identity.json').write_text(json.dumps({
        'actual_emulator_entry': 'validloader raw binary, not Linux directly',
        'loader_sha256': hashlib.sha256(raw).hexdigest(), 'link_base': hex(text_base),
        'outer_Image_text_offset': hex(offset), 'artificial_cache_fixture': not production,
        'embedded_payloads': payloads, 'model': 'virt/gicv2/cortex-a53/1CPU/1GiB/PL011',
        'hardware_boundary': 'Generic board; Samsung board/SBOOT/TrustZone/DECON not emulated'
    }, indent=2) + '\n')


def audit_idmap(qmp, out, layout, spec, regs):
    assert layout['idmap_root_level'] == 0
    assert regs[5] & layout['TCR_DS_mask'] == 0, 'Initial C53 walk requires DS=0'
    mask = 0x0000fffffffff000
    start, end = layout['idmap_root_physical'], layout['idmap_pool_end_physical']
    root = regs[8] & mask
    assert root == start
    tables = {}; leaves = []; budget = [0]
    table_dir = out / 'tables'; table_dir.mkdir(exist_ok=True)
    def table(addr):
        assert addr % 4096 == 0 and start <= addr <= end - 4096, 'Table allocation escaped reserved pool'
        if addr not in tables:
            f = table_dir / (hex(addr) + '.bin')
            qmp.call('pmemsave', {'val': addr, 'size': 4096, 'filename': str(f)})
            tables[addr] = struct.unpack('<512Q', f.read_bytes())
        return tables[addr]
    def walk(addr, level, prefix, ancestors):
        assert addr not in ancestors, 'Page-table cycle'
        span = 1 << (12 + 9 * (3 - level))
        for i, desc in enumerate(table(addr)):
            budget[0] += 1
            assert budget[0] < 20000
            if not desc & 1:
                continue
            va = prefix + i * span
            if level < 3 and desc & 3 == 3:
                walk(desc & mask, level + 1, va, ancestors | {addr})
            else:
                assert (level == 2 and desc & 3 == 1) or (level == 3 and desc & 3 == 3)
                leaves.append({'va': va, 'pa': (desc & mask) & ~(span - 1), 'bytes': span,
                               'descriptor': desc, 'level': level})
    walk(root, 0, 0, set())
    def lookup(va):
        found = [x for x in leaves if x['va'] <= va < x['va'] + x['bytes']]
        assert len(found) <= 1
        return found[0] if found else None
    window = spec['identity_map']; count = 0
    for va in range(window['start'], window['end'], 4096):
        leaf = lookup(va); assert leaf and leaf['pa'] + va - leaf['va'] == va
        desc = leaf['descriptor']; index = (desc >> 2) & 7
        assert index == layout['normal_nc_index'] and (regs[6] >> (index * 8)) & 255 == 0x44
        assert desc & (1 << 10) and desc & (1 << 53) and desc & (1 << 54)
        assert desc & ((1 << 6) | (1 << 7)) == 0, 'Expected privileged RW'
        assert desc & 0x300 == 0x300, 'Expected shared mapping for DS=0'
        count += 1
    assert lookup(window['start'] - 4096) is None and lookup(window['end']) is None
    fb0, fb1 = spec['framebuffer_base'], spec['framebuffer_base'] + spec['stride'] * spec['height']
    for leaf in leaves:
        if leaf['pa'] < fb1 and leaf['pa'] + leaf['bytes'] > fb0:
            assert leaf['va'] == leaf['pa'] and window['start'] <= leaf['pa']
            assert leaf['pa'] + leaf['bytes'] <= window['end'], 'Unexpected framebuffer alias or broad map'
    ttbr1 = regs[9] & mask
    assert ttbr1 == layout['reserved_root_physical']
    f = out / 'reserved-ttbr1.bin'
    qmp.call('pmemsave', {'val': ttbr1, 'size': 4096, 'filename': str(f)})
    assert f.read_bytes() == bytes(4096), 'Unexpected initial TTBR1 alias'
    highwater = max(tables) + 4096
    assert highwater <= end
    result = {'result': 'PASS', 'TTBR0': hex(regs[8]), 'TTBR1': hex(regs[9]),
              'root_level': 0, 'TCR_DS': 0, 'framebuffer_pages': count,
              'framebuffer_mapping': 'identity/Normal-NC/RW/PXN/UXN/AF/shared, MAIR=0x44',
              'unmapped_guard_pages': [hex(window['start'] - 4096), hex(window['end'])],
              'table_pages': [hex(v) for v in sorted(tables)], 'pool_end': hex(end),
              'observed_highwater': hex(highwater), 'TTBR1_initially_empty': True,
              'leaves': leaves}
    (out / 'page-walk.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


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
    parser.add_argument('--incoming-cache', choices=['0', '1'], required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    spec = json.loads(args.spec.read_text())
    layout = json.loads(args.layout.read_text())
    expected = expected_pixels(spec)
    (out / 'expected-framebuffer.bin').write_bytes(expected)
    validate_loader_inputs(args, out)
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
                        incoming = re.search(r'ARM64 handoff CurrentEL=4 SCTLR=([0-9a-f]+)', text)
                        assert incoming and bool(int(incoming[1], 16) & 4) == (args.incoming_cache == '1')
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
                        assert regs[4] & 0x1005 == 0x1005, 'Actual MMU/cache must be enabled'
                        mapping = audit_idmap(qmp, out, layout, spec, regs)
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
                            'boot_mode_x20': hex(regs[20]), 'FDT_x21': hex(regs[21]), 'TTBR0_x8': hex(regs[8]), 'TTBR1_x9': hex(regs[9]),
                            'saved_boot_args': [hex(v) for v in struct.unpack('<4Q', args_bytes)]
                        }, indent=2) + '\n')
                        qmp.call('cont')
                        time.sleep(0.08)
                        qmp.call('stop')
                        second_regs = qmp.call('human-monitor-command', {'command-line': 'info registers'})
                        (out / 'registers-second.txt').write_text(second_regs)
                        second_pc = int(re.search(r'\bPC=([0-9a-fA-F]+)', second_regs)[1], 16)
                        assert second_pc in (layout['hold_physical'], layout['hold_physical'] + 4)
                        qmp.call('pmemsave', {'val': spec['framebuffer_base'], 'size': len(expected),
                                            'filename': str(out / 'after-second.bin')})
                        second = (out / 'after-second.bin').read_bytes()
                        assert second == expected
                        history.append({'PC': hex(second_pc), 'framebuffer_sha256': hashlib.sha256(second).hexdigest()})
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
                          'boundary': 'Actual validloader, MMU-enabled RAM/PC/registers/PTEs observed; no Samsung scanout emulated'}
                (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
