#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Add exact on5xelte GPU dependencies, with a mandatory thermal probe gate."""
from pathlib import Path
import argparse
import json
import re
import subprocess

def stage(dtb):
    def get(node, name):
        return subprocess.check_output(['fdtget', '-t', 'x', dtb, node, name], text=True).strip()
    def put(node, name, values, kind='x'):
        subprocess.run(['fdtput', '-p', '-t', kind, dtb, node, name, *map(str, values)], check=True)
    for node, expected in [('/clock-controller@10460000', '0 10460000 1000'),
                           ('/system-controller@11c80000', '0 11c80000 10000')]:
        if get(node, 'reg') != expected:
            raise ValueError('Unexpected dependency address: ' + node)
    if get('/', '#address-cells') != '2' or get('/', '#size-cells') != '1':
        raise ValueError('Unexpected phone DT address geometry')
    text = subprocess.check_output(['dtc', '-I', 'dtb', '-O', 'dts', dtb], text=True)
    phandle = max(int(x, 16) for x in re.findall(r'phandle = <0x([0-9a-f]+)>;', text)) + 1
    pmic = '/speedy@10510000/pmic@0'
    if 'samsung,s2mpu06-pmic' not in subprocess.check_output(['fdtget', dtb, pmic, 'compatible'], text=True):
        raise ValueError('Expected qualified PMIC owner')
    rail = pmic + '/regulators/buck1'
    domain = '/power-domain-g3d'
    clock = '/clock-controller@11460000'
    gpu = '/gpu@11400000'
    for node, ident in [(rail, phandle), (domain, phandle + 1), (clock, phandle + 2)]:
        put(node, 'phandle', [format(ident, 'x')])
    put(rail, 'regulator-name', ['BUCK1 firmware-owned'], 's')
    put(rail, 'status', ['okay'], 's')
    put(domain, 'compatible', ['samsung,exynos7570-g3d-pd'], 's')
    put(domain, '#power-domain-cells', ['0'])
    put(domain, 'samsung,pmu', [get('/system-controller@11c80000', 'phandle')])
    put(domain, 'mali-supply', [format(phandle, 'x')])
    put(clock, 'compatible', ['samsung,exynos7570-cmu-g3d'], 's')
    put(clock, 'reg', ['0', '11460000', '1000', '0', '10460000', '1000'])
    put(clock, 'reg-names', ['cmu', 'mif-g3d'], 's')
    put(clock, '#clock-cells', ['0'])
    mif, osc = get('/clock-controller@10460000', 'phandle'), get('/oscclk', 'phandle')
    # Existing accepted MIF header: mux shared0/1/2 = IDs 4/5/6.
    put(clock, 'clocks', [osc, mif, '4', mif, '5', mif, '6'])
    put(clock, 'clock-names', ['oscclk', 'shared0', 'shared1', 'shared2'], 's')
    put(clock, 'power-domains', [format(phandle + 1, 'x')])
    put(gpu, 'compatible', ['samsung,exynos7570-mali', 'arm,mali-t720'], 's')
    put(gpu, 'reg', ['0', '11400000', '5000'])
    # Stock JOB282 / MMU283 / GPU281; GIC level-high encoding 4.
    put(gpu, 'interrupts', ['0', '11a', '4', '0', '11b', '4', '0', '119', '4'])
    put(gpu, 'interrupt-names', ['job', 'mmu', 'gpu'], 's')
    put(gpu, 'clocks', [format(phandle + 2, 'x')])
    put(gpu, 'clock-names', ['core'], 's')
    put(gpu, 'power-domains', [format(phandle + 1, 'x')])
    put(gpu, 'mali-supply', [format(phandle, 'x')])
    for node in [domain, clock, gpu]:
        put(node, 'status', ['okay'], 's')
    return {'nodes': [rail, domain, clock, gpu], 'GPU_activation': 'guarded candidate, hardware qualification pending',
            'thermal_guard': 'on5xelte-g3d-tmu must provide a valid temperature below 76000mC before domain probe',
            'OPPs': False, 'dma_coherent': False, 'shared_rail': 'read-only real PMIC provider'}

if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('dtb', type=Path)
    args = p.parse_args(); print(json.dumps(stage(args.dtb)))
