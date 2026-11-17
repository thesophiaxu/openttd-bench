#!/usr/bin/env python3
"""Offline engine qualification for all pinned FIRS economies (no inference).

Usage: python scripts/verify_firs_profiles.py --install PATH --out outputs/firs-qualification
Uses a COPY of the installation, loopback ports, fresh worlds and read-only queries.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'image')]
from init_game import Paths, patch_speed, stage_scripts, write_cfg
import fetch_content
from server.admin_client import AdminClient
from openttd_bench.industry_sets import FIRSConfig
from openttd_bench.tasks.mixed_hogex_realtime_10y import spec


def qualify(install: Path, out: Path, base_port: int) -> dict:
    paths = Paths.make(ROOT / 'image', out / 'engine')
    if paths.install.resolve() == install.resolve():
        raise ValueError('qualification must not modify the source installation')
    shutil.copytree(install, paths.install, dirs_exist_ok=True)
    paths.home.mkdir(parents=True, exist_ok=True)
    fetch_content.install_newgrfs(paths.cache, paths.install, [g.model_dump() for g in FIRSConfig().newgrfs()])
    stage_scripts(paths)
    binary = patch_speed(paths, 75)
    profiles = {}
    for economy in ['temperate_basic', 'arctic_basic', 'tropic_basic', 'steeltown', 'in_a_hot_country']:
        s = spec(101, llm_seats=1, hogex_seats=1, starting_cash=800000, loans=False,
                 firs={'economy': economy}, infrastructure_maintenance=True)
        world = s.world()
        world['ports'] = {'game': base_port, 'admin': base_port + 1, 'api': base_port + 2}
        password = secrets.token_hex(12)
        cfg = write_cfg(paths, world, password, secrets.token_hex(12))
        with (out / f'{economy}.log').open('wb') as log:
            proc = subprocess.Popen([str(binary), '-D', f'127.0.0.1:{base_port}', '-g', '-G', '101',
                                     '-c', str(cfg), '-x', '-d', 'script=3'],
                                    cwd=paths.install, env={**os.environ, 'HOME': str(paths.home)},
                                    stdout=log, stderr=subprocess.STDOUT)
            a = AdminClient('127.0.0.1', base_port + 1, password)
            try:
                a.start()
                if not a.wait_ready(40):
                    raise RuntimeError(f'{economy}: admin port not ready; see log')
                time.sleep(2)
                a.rcon('pause')
                result = a.gs_send({'id': 'profile', 'configure': world}, 1, 30).items[0]
                observed = {r['id']: r['label'] for r in result['cargos']}
                assert observed == {r.id: r.label for r in s.cargos}, economy
                settings = {key: a.rcon(f'setting {key}') for key in ['economy.infrastructure_maintenance',
                            *[f'linkgraph.distribution_{x}' for x in ['pax', 'mail', 'armoured', 'default']]]}
                a.rcon('start_ai LLMCompany')
                time.sleep(.5)
                engines = {}
                for mode in ['rail', 'road']:
                    rows = a.gs_send({'id': mode, 'seat': 0, 'items': [
                        {'i': 0, 'cmd': f'{mode}.engines', 'args': {}, 'validate': False}]}, 1, 30).items[0]
                    assert rows['ok'], rows
                    engines[mode] = rows['result']['engines']
                    supported = {c for e in engines[mode] for c in e['refit_cargos']}
                    assert set(observed.values()) <= supported, (economy, mode, set(observed.values()) - supported)
                profiles[economy] = {'spec_hash': s.spec_hash, 'cargos': result['cargos'],
                                     'settings': settings, 'engines': engines}
                print(f'{economy}: {len(observed)} cargos verified; every cargo haulable by rail and road', flush=True)
            finally:
                a.stop()
                proc.terminate()
                try:
                    proc.wait(15)
                except subprocess.TimeoutExpired:
                    proc.kill(); proc.wait()
        # Avoid admin socket TIME_WAIT collisions across fresh worlds.
        base_port += 3
    report = {'engine': '15.3', 'binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest(), 'profiles': profiles}
    (out / 'qualification.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--base-port', type=int, default=41079)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    qualify(args.install.resolve(), args.out.resolve(), args.base_port)
