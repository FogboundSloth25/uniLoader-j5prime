#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""No hardware: ensure optional BOOT dispatch remains explicit and PFM-only."""
from pathlib import Path
import importlib.util
import json
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('flash_cli_fixture', Path(__file__).with_name('validloader.py'))
cli = importlib.util.module_from_spec(spec); spec.loader.exec_module(cli)

def rejects(call):
    try:
        call()
    except (ValueError, OSError, subprocess.SubprocessError):
        return
    raise AssertionError('Required refusal did not occur')

def main():
    with tempfile.TemporaryDirectory(prefix='flash-cli-fixture-') as tmp:
        root = Path(tmp)
        args = SimpleNamespace(update_loader=True, pfm_config=None, programmer=None, loader_receipt=None, loader_wear_permit=None)
        package = SimpleNamespace(manifest={'components': {'loader': {}}}, chunks=lambda name: iter([(0, b'ANDROID!' + bytes(504))]))
        rejects(lambda: cli.loader_options(args, package))
        for name in ['pfm_config', 'programmer']:
            p = root / name; p.write_text('fixture'); setattr(args, name, p)
        args.loader_receipt = root / 'receipt.json'
        cli.loader_options(args, package)
        rejects(lambda: cli.loader_options(args, SimpleNamespace(manifest={'components': {}})))
        class Connection:
            device = {'usb_path': '1-7'}
            def __init__(self): self.calls = []; self.mode = 'menu'
            def call(self, method, path, value=None):
                self.calls.append((method, path, value))
                if path == 'mode': self.mode = value['mode']
                return {'mode': self.mode, 'mode_ready': True, 'pfm_ready': self.mode == 'pfm'}
        # An isolated or old service can accept requests without changing the UI.
        class Unwired(Connection):
            def call(self, method, path, value=None):
                return {'mode': 'pfm', 'pfm_ready': False}
        rejects(lambda: cli.request_mode(Unwired(), 'pfm', timeout=0))
        class Delayed(Connection):
            def call(self, method, path, value=None):
                result = super().call(method, path, value)
                if len(self.calls) < 3: result['mode_ready'] = result['pfm_ready'] = False
                return result
        with patch.object(cli.time, 'sleep', lambda _: None):
            assert cli.request_mode(Delayed(), 'pfm')['pfm_ready'] is True
        assert cli.request_mode(Connection(), 'boot')['boot_verified'] is False
        connection = Connection(); calls = []
        def fake_pfm(command, **kwargs):
            calls.append(command)
            assert command[1].endswith('/validloader-pfm.py')
            assert command[command.index('--partition')+1] == 'BOOT'
            assert Path(command[command.index('--input')+1]).read_bytes() == b'ANDROID!' + bytes(504)
            assert '--transport' in command and '--programmer' in command and '--config' in command
            args.loader_receipt.write_text(json.dumps({'state': 'verified'}))
            return SimpleNamespace(stderr='')
        with patch.object(cli.subprocess, 'run', fake_pfm):
            assert cli.update_loader(args, package, connection)['state'] == 'verified'
        assert len(calls) == 1
        assert [c[2]['mode'] for c in connection.calls if c[1] == 'mode'] == ['pfm', 'flash']
        rejects(lambda: cli.loader_options(args, package))
        args.loader_receipt.unlink(); connection = Connection(); calls.clear()
        def ambiguous(command, **kwargs):
            calls.append(command); args.loader_receipt.write_text('{"state":"intent"}')
            raise subprocess.CalledProcessError(1, command, stderr='lost acknowledgement')
        with patch.object(cli.subprocess, 'run', ambiguous):
            rejects(lambda: cli.update_loader(args, package, connection))
        assert len(calls) == 1 and args.loader_receipt.exists()
        assert [c[2]['mode'] for c in connection.calls if c[1] == 'mode'] == ['pfm']
    print(json.dumps({'result': 'PASS', 'checks': ['explicit loader flag and required credentials',
          'package must contain loader', 'BOOT routed only through existing authenticated PFM client',
          'verified receipt before returning Flash', 'existing receipt refuses duplicate write',
          'ambiguous raw write never retried', 'unwired mode request fails',
          'delayed PFM readiness awaited', 'Boot request does not claim a verified boot'],
          'scope': 'dispatch and refusal flow; PFM and USB are mocked; zero hardware actions'}))

if __name__ == '__main__':
    main()
