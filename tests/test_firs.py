"""Pinned FIRS economies, safe acquisition, cargo identities and maintenance."""
import hashlib
import json
import sys
import tarfile
from io import BytesIO
from pathlib import Path

import pytest

from openttd_bench.industry_sets import FIRSConfig
from openttd_bench.payload import build_client_payload, build_server_payload
from openttd_bench.task_spec import NewGRF
from openttd_bench.tasks.mixed_hogex_realtime_10y import spec

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'image'))
import fetch_content
from init_game import Paths, verify_cargo_table, verify_economy_settings, write_cfg
from server.policy import apply


def test_opt_in_preserves_historical_world():
    s = spec(101)
    assert s.newgrfs == []
    assert 'infrastructure_maintenance' not in s.world()['rules']
    assert 'cargo_distribution' not in s.world()['rules']
    assert s.cargo_id('PASS') == 0


@pytest.mark.parametrize(('economy', 'count', 'parameter'), [
    ('temperate_basic', 18, 0), ('arctic_basic', 19, 1), ('tropic_basic', 19, 2),
    ('steeltown', 62, 3), ('in_a_hot_country', 29, 4),
])
def test_profiles(economy, count, parameter):
    profile = FIRSConfig(economy=economy)
    s = spec(101, firs={'economy': economy}, infrastructure_maintenance=True)
    assert len(s.cargos) == count
    assert s.newgrfs[0].parameters == [parameter]
    assert s.cargos == profile.cargos()
    assert 'Cargo distribution is MANUAL' in s.companies[0].prompt
    assert 'INFRASTRUCTURE MAINTENANCE: ON' in s.companies[0].prompt
    for row in s.cargos:
        assert f'{row.label} (id {row.id}): {row.name}' in s.companies[0].prompt
    assert len({r.label for r in s.cargos}) == count
    assert s.world()['rules']['infrastructure_maintenance'] is True
    assert 'cargo_distribution' not in s.world()['rules']
    assert s.spec_hash != spec(101).spec_hash


@pytest.mark.parametrize('firs', [{'economy': 'typo'}, {'version': 'latest'}, {'economy': 'temperate_basic', 'oops': 1}])
def test_bad_profiles_fail_closed(firs):
    with pytest.raises(ValueError):
        spec(101, firs=firs)


def test_world_and_payload_use_non_vanilla_table():
    s = spec(101, firs={})
    assert s.cargo_id('PASS') == 14
    assert s.cargo_id('MAIL') == 12
    assert 'PASS (id 0)' not in s.companies[0].prompt
    with tarfile.open(fileobj=BytesIO(build_client_payload(s)), mode='r:gz') as tar:
        assert json.load(tar.extractfile('client/openttd_client/cargo_table.json')) == s.cargo_table()
    with tarfile.open(fileobj=BytesIO(build_server_payload(s, {})), mode='r:gz') as tar:
        w = json.load(tar.extractfile('world.json'))
        assert w['newgrfs'] == [g.model_dump() for g in s.newgrfs]
        assert w['cargo_table'] == s.cargo_table()


def test_config_contains_exact_economy_and_standard_maintenance(tmp_path):
    s = spec(101, firs={'economy': 'steeltown'}, infrastructure_maintenance=True)
    cfg = write_cfg(Paths.make(tmp_path, tmp_path / 'dev'), s.world(), 'private', 'private').read_text()
    assert 'FIRS_Industries_5-5.2.0/firs.grf = 3' in cfg
    assert 'ECS__FIRS_vehicle_set-2014.11.26/EFrefit.grf = ' in cfg
    assert 'infrastructure_maintenance = true' in cfg
    for cargo in ['pax', 'mail', 'armoured', 'default']:
        assert f'distribution_{cargo} = 0' in cfg
    assert 'inflation = false' in cfg


def test_runtime_cargo_mismatch_fails():
    w = spec(101, firs={}).world()
    with pytest.raises(SystemExit, match='cargo table mismatch'):
        verify_cargo_table(w, {'cargos': [{'id': 0, 'label': 'PASS'}]})
    verify_cargo_table(w, {'cargos': w['cargo_table']})


def test_runtime_settings_verified_not_just_written():
    class Admin:
        bad = False
        def rcon(self, cmd):
            value = 'false' if self.bad else 'true' if 'maintenance' in cmd else '0'
            return [f"Current value for '{cmd[8:]}' is '{value}' (min: 0, max: 2, def: 0)."]
    a = Admin()
    w = spec(101, firs={}, infrastructure_maintenance=True).world()
    verify_economy_settings(a, w)
    a.bad = True
    with pytest.raises(SystemExit, match='economy setting mismatch'):
        verify_economy_settings(a, w)


def test_maintenance_costs_are_own_only():
    row = {'id': 1, 'cash': 2, 'infrastructure_maintenance': {'monthly_total': 123}}
    assert 'infrastructure_maintenance' not in apply('inspect.company', 0, row)
    assert apply('inspect.company', 1, row)['infrastructure_maintenance']['monthly_total'] == 123


def test_grf_parameters_and_paths_validated():
    g = FIRSConfig().newgrfs()[0].model_dump()
    for overrides in [{'parameters': [-1]}, {'parameters': [2**32]}, {'grf_path': '../firs.grf'}, {'filename': '../asset.tar.gz'}]:
        with pytest.raises(ValueError):
            NewGRF.model_validate({**g, **overrides})


def test_install_verifies_extracted_grf(tmp_path, monkeypatch):
    archive = tmp_path / 'asset.tar.gz'
    data = b'test grf'
    with tarfile.open(archive, 'w:gz') as tar:
        item = tarfile.TarInfo('test/file.grf'); item.size = len(data)
        tar.addfile(item, BytesIO(data))
    monkeypatch.setattr(fetch_content, 'fetch', lambda cache, assets: {'test': archive})
    grf = {'url': 'https://example.invalid/asset', 'sha256': '0'*64, 'filename': 'asset.tar.gz',
           'grfid': 'test', 'grf_path': 'test/file.grf', 'grf_sha256': hashlib.sha256(data).hexdigest()}
    fetch_content.install_newgrfs(tmp_path, tmp_path / 'install', [grf])
    assert (tmp_path / 'install/newgrf/test/file.grf').read_bytes() == data
    with pytest.raises(RuntimeError, match='checksum mismatch'):
        fetch_content.install_newgrfs(tmp_path, tmp_path / 'install', [{**grf, 'grf_sha256': '0'*64}])
