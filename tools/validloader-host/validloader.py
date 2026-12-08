#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Linux CLI for validloader USB modes and signed Nura Flash packages."""
import argparse
import base64
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from flash_package import Package, ProtocolError, build
from pfm_protocol import canonical, decode_json

def devices():
    rows = []
    for path in Path('/sys/bus/usb/devices').glob('*'):
        try:
            if (path / 'idVendor').read_text().strip() != '1d6b' or (path / 'idProduct').read_text().strip() != '0104':
                continue
            if 'validloader' not in (path / 'product').read_text().strip():
                continue
            for interface in Path('/sys/bus/usb/devices').glob(path.name + ':*/net/*'):
                rows.append({'usb_path': path.name, 'interface': interface.name})
        except OSError:
            continue
    return rows

class Connection:
    def __init__(self, usb_path=None):
        rows = devices()
        if usb_path:
            rows = [r for r in rows if r['usb_path'] == usb_path]
        if len(rows) != 1:
            raise ProtocolError('Connect one validloader USB device, or select --usb-path')
        self.device = rows[0]
        result = subprocess.run(['ip', '-j', '-4', 'address', 'show', 'dev', rows[0]['interface']],
                                check=True, capture_output=True, text=True)
        addresses = {a['local'] for r in json.loads(result.stdout) for a in r.get('addr_info', [])}
        if '172.31.57.1' not in addresses:
            raise ProtocolError('USB host setup required. Run: sudo ip address replace 172.31.57.1/30 dev ' +
                                rows[0]['interface'] + '; sudo ip link set ' + rows[0]['interface'] + ' up')
        route = subprocess.run(['ip', '-j', 'route', 'get', '172.31.57.2', 'from', '172.31.57.1'], check=True, capture_output=True, text=True)
        if any(r.get('dev') != rows[0]['interface'] for r in json.loads(route.stdout)):
            raise ProtocolError('USB route differs from the selected physical interface')

    def call(self, method, path, data=None, binary=False):
        body = data if binary else canonical(data) if data is not None else None
        c = http.client.HTTPConnection('172.31.57.2', 45874, timeout=360 if path in ['commit', 'begin'] else 30,
                                       source_address=('172.31.57.1', 0))
        try:
            c.connect()
            c.request(method, '/v1/' + path, body=body,
                      headers={'Content-Type': 'application/octet-stream' if binary else 'application/json'})
            response = c.getresponse()
            raw = response.read((2 << 20) + 1)
            if len(raw) > 2 << 20:
                raise ProtocolError('Device response too large')
            value = decode_json(raw, maximum=2 << 20)
            if response.status != 200 or 'error' in value and value['error']:
                raise ProtocolError(value.get('error', 'USB request failed'))
            return value
        finally:
            c.close()

def connect_wait(usb_path, timeout=120):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        try:
            c = Connection(usb_path); c.call('GET', 'status'); return c
        except (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError) as e:
            last = e; time.sleep(.5)
    raise ProtocolError('USB device did not become ready: ' + str(last))

def request_mode(connection, mode, timeout=20):
    result = connection.call('POST', 'mode', {'mode': mode})
    if result.get('reboot_to_loader'):
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            time.sleep(.5)
            try:
                next_connection = Connection(connection.device['usb_path'])
                next_state = next_connection.call('GET', 'status')
                if next_state.get('environment') != 'nura':
                    return request_mode(next_connection, mode, timeout)
            except (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError):
                continue
        raise ProtocolError('Nura requested reboot, but validloader did not return; no storage write attempted')
    # Boot deliberately reboots; an accepted request is not proof of a booted OS.
    if mode == 'boot':
        return {**result, 'request_accepted': True,
                'boot_verified': result.get('environment') == 'nura' and result.get('graphical_ready') is True}
    deadline = time.monotonic() + timeout
    while True:
        result = connection.call('GET', 'status')
        if result.get('error'):
            raise ProtocolError(result['error'])
        if result.get('mode') == mode and result.get('mode_ready') is True:
            if mode != 'pfm' or result.get('pfm_ready') is True:
                return result
        if time.monotonic() >= deadline:
            raise ProtocolError(mode.upper() + ' did not become ready. The mode request was accepted, '
                                'but the installed menu did not complete it; no storage write attempted.')
        time.sleep(.25)

def loader_options(args, package):
    if not args.update_loader:
        return
    if 'loader' not in package.manifest['components']:
        raise ProtocolError('Package has no replacement loader')
    if not args.pfm_config or not args.programmer or not args.loader_receipt:
        raise ProtocolError('--update-loader needs --pfm-config, --programmer and --loader-receipt')
    if not args.pfm_config.is_file() or not args.programmer.is_file():
        raise ProtocolError('PFM configuration or signed programmer is absent')
    if args.loader_receipt.exists():
        raise ProtocolError('Loader receipt exists. Inspect PFM status/readback before another BOOT write.')
    if args.loader_wear_permit and not args.loader_wear_permit.is_file():
        raise ProtocolError('Loader media permit is absent')
    if not Path(__file__).with_name('validloader-pfm.py').is_file():
        raise ProtocolError('Authenticated PFM client is absent')

def update_loader(args, package, connection):
    # No automatic retry here: a missing acknowledgement cannot authorize a
    # second raw BOOT write. The existing PFM receipt and wear policy govern it.
    print('WARNING: replacing validloader in the BOOT partition through authenticated PFM.', file=sys.stderr)
    with tempfile.TemporaryDirectory(prefix='validloader-boot-') as temporary:
        image = Path(temporary) / 'boot.img'
        with image.open('xb') as f:
            for _, data in package.chunks('loader'):
                f.write(data)
            f.flush(); os.fsync(f.fileno())
        request_mode(connection, 'pfm')
        command = [sys.executable, str(Path(__file__).with_name('validloader-pfm.py')),
                   '--config', str(args.pfm_config), '--programmer', str(args.programmer),
                   '--usb-path', connection.device['usb_path'], '--transport', 'usb-ecm', '--yes',
                   'write', '--partition', 'BOOT', '--input', str(image), '--receipt', str(args.loader_receipt),
                   '--pad-to-sector']
        if args.loader_wear_permit:
            command += ['--wear-permit', str(args.loader_wear_permit)]
        result = subprocess.run(command, check=True, capture_output=True, text=True)
        receipt = json.loads(args.loader_receipt.read_text())
        if receipt.get('state') != 'verified':
            raise ProtocolError('PFM did not confirm verified BOOT; inspect receipt and device status')
        if result.stderr:
            print(result.stderr.rstrip(), file=sys.stderr)
        request_mode(connection, 'flash')
        return receipt

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--usb-path'); p.add_argument('--json', action='store_true')
    p.add_argument('--key', type=Path, default=Path(__file__).with_name('package-signing.pub.pem'))
    sub = p.add_subparsers(dest='command', required=True)
    for name in ['devices', 'status', 'logs', 'diagnostics']:
        sub.add_parser(name)
    mode = sub.add_parser('mode'); mode.add_argument('mode', choices=['boot', 'flash', 'pfm'])
    inspect = sub.add_parser('inspect'); inspect.add_argument('package', type=Path)
    for name in ['flash', 'resume']:
        flash = sub.add_parser(name); flash.add_argument('package', type=Path)
        flash.add_argument('--kernel-only', action='store_true')
        flash.add_argument('--erase-userdata', action='store_true')
        flash.add_argument('--allow-unsigned', action='store_true', help='Requires physical VolUp+VolDown for this package')
        flash.add_argument('--update-loader', action='store_true', help='Explicitly replace BOOT through authenticated PFM after installing Nura')
        flash.add_argument('--pfm-config', type=Path)
        flash.add_argument('--programmer', type=Path)
        flash.add_argument('--loader-receipt', type=Path)
        flash.add_argument('--loader-wear-permit', type=Path, help='Optional owner-signed permit for the exact worn-card BOOT transaction')
    reset = sub.add_parser('factory-reset'); reset.add_argument('--yes-erase-user-data', action='store_true')
    pack = sub.add_parser('pack')
    for name in ['kernel', 'initramfs', 'dtb', 'rootfs', 'signing-key', 'out', 'provenance']:
        pack.add_argument('--' + name, type=Path, required=True)
    pack.add_argument('--build', required=True); pack.add_argument('--loader', type=Path)
    a = p.parse_args()
    if a.command == 'devices':
        result = devices()
    elif a.command == 'pack':
        inputs = {n: getattr(a, n) for n in ['kernel', 'initramfs', 'dtb', 'rootfs']}
        if a.loader:
            inputs['loader'] = a.loader
        result = {'manifest': build(a.out, a.build, inputs, a.signing_key, json.loads(a.provenance.read_text())),
                  'package': str(a.out)}
    elif a.command == 'inspect':
        package = Package(a.package, a.key)
        try:
            package.verify(); result = package.manifest
        finally:
            package.close()
    elif a.command in ['flash', 'resume']:
        package = Package(a.package, a.key, bypass=a.allow_unsigned)
        try:
            package.verify()
            loader_options(a, package)
            if 'loader' in package.manifest['components']:
                print('WARNING: this package contains a replacement validloader BOOT image. ' +
                      ('BOOT will be replaced through authenticated PFM after the system is verified.' if a.update_loader else
                       'Use --update-loader with PFM credentials to install it.'), file=sys.stderr)
            c = connect_wait(a.usb_path)
            request_mode(c, 'flash')
            begin = {'manifest': base64.b64encode(package.raw).decode(),
                     'signature': base64.b64encode(package.signature).decode(),
                     'kernel_only': a.kernel_only, 'erase_userdata': a.erase_userdata,
                     'restart_committed': a.command == 'flash'}
            try:
                result = c.call('POST', 'begin', begin)
            except (OSError, http.client.HTTPException):
                begin['erase_userdata'] = False; begin['restart_committed'] = False
                c = connect_wait(a.usb_path)
                request_mode(c, 'flash')
                result = c.call('POST', 'begin', begin)
            # Never replay a formatting request after an ambiguous USB failure.
            begin['erase_userdata'] = False
            begin['restart_committed'] = False
            names = result['names']
            total = sum(package.manifest['components'][n]['size'] for n in names)
            start = time.monotonic()
            for name in names:
                for index, data in package.chunks(name, result['chunks'][name]):
                    while True:
                        try:
                            result = c.call('PUT', 'chunk/' + name + '/' + str(index), data, binary=True)
                            break
                        except (OSError, http.client.HTTPException):
                            print('USB disconnected. Waiting to resume the same verified package...', file=sys.stderr)
                            c = connect_wait(a.usb_path)
                            request_mode(c, 'flash')
                            result = c.call('POST', 'begin', begin)
                    done = sum(min(result['chunks'][n] * (4 << 20), package.manifest['components'][n]['size']) for n in names)
                    if not a.json:
                        print(f'\rFlashing {100 * done / total:5.1f}%  {done}/{total} bytes  '
                              f'{done / max(.1, time.monotonic()-start) / (1 << 20):.1f} MiB/s',
                              end='', file=sys.stderr, flush=True)
            while True:
                try:
                    result = c.call('POST', 'commit', {})
                    break
                except (OSError, http.client.HTTPException):
                    print('USB disconnected during verification. Checking the durable transaction...', file=sys.stderr)
                    c = connect_wait(a.usb_path)
                    request_mode(c, 'flash')
                    result = c.call('POST', 'begin', begin)
            if not a.json:
                print('\nFlash verified successfully.', file=sys.stderr)
            if a.update_loader:
                result['loader'] = update_loader(a, package, c)
        finally:
            package.close()
    else:
        c = connect_wait(a.usb_path)
        if a.command in ['status', 'diagnostics']:
            result = c.call('GET', a.command)
        elif a.command == 'mode':
            result = request_mode(c, a.mode)
        elif a.command == 'factory-reset':
            if not a.yes_erase_user_data:
                raise ProtocolError('Factory reset erases user data. Pass --yes-erase-user-data to confirm.')
            request_mode(c, 'flash')
            result = c.call('POST', 'factory-reset', {'erase_user_data': True})
        else:
            result = c.call('GET', 'logs')
    print(json.dumps(result, indent=2 if not a.json else None))

if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError) as e:
        print('validloader: ' + str(e), file=sys.stderr); raise SystemExit(1)
