import json
from pathlib import Path
import tomllib

import pytest

from scripts import run_frontier as runner


def predecessor(tmp_path):
    (tmp_path/'pyproject.toml').write_text('[project]\nname="test-fixture"\n')
    (tmp_path/'uv.lock').write_text('version = 1\n')
    original = tmp_path/'outputs/frontier-20261125'
    original.mkdir(parents=True)
    runs=[]
    launched=0
    for seed in (101,202,303):
        for key,model,harness,version in runner.MODELS:
            out=original/f'{key}-s{seed}'
            out.mkdir()
            item={'key':f'{key}-s{seed}','model':model,'seed':seed,'harness':harness,'version':version,
                  'out':str(out),'status':'blocked_gateway_protocol' if harness=='antigravity' else 'prepared'}
            if harness!='antigravity':
                cfg=tmp_path/'configs/prime'/f'{key}-{seed}.toml'
                cfg.parent.mkdir(parents=True,exist_ok=True)
                cfg.write_text(f'model="{model}"\n[env.taskset]\nprogress_dir="{out}/progress"\nsave_dir="{out}/saves"\n')
                item['config']=str(cfg)
                if launched<6:
                    item.update(status='failed',started_unix=1,pid=123,exit_code=130,finished_unix=2)
                    launched+=1
                (out/'evidence.txt').write_text('retained original evidence')
            runs.append(item)
    path=original/'series.json'
    path.write_text(json.dumps({'status':'stopped','runs':runs,'methodology':{'llm_seats':1,'hogex_seats':1}}))
    return path


def test_authorized_replacement_preserves_history_and_attempt_cap(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    path=predecessor(tmp_path)
    before=path.read_bytes()
    root=tmp_path/'outputs/new-subscription-batch'
    monkeypatch.setattr(runner,'ROOT',root)
    runner.prepare_subscriptions()
    plan=json.loads((root/'series.json').read_text())
    assert plan['prior_attempts']==6 and plan['max_games']==12 and plan['total_attempt_cap']==18
    assert plan['max_concurrency']==6
    assert len(plan['runs'])==12
    assert {(x['model'],x['seed']) for x in plan['runs']} == {
        (model,seed) for _,model,harness,_ in runner.MODELS if harness!='antigravity' for seed in (101,202,303)}
    assert path.read_bytes()==before
    for item in plan['runs']:
        assert item['status']=='prepared' and 'pid' not in item and 'started_unix' not in item
        cfg=tomllib.loads(Path(item['config']).read_text())
        assert cfg['env']['taskset']['save_dir']==item['out']+'/saves'
        assert Path(item['previous_entry']).parent.joinpath('evidence.txt').read_text()=='retained original evidence'
        spec=json.loads((Path(item['out'])/'planned-spec.json').read_text())
        assert spec['companies'][0]['harness_model']==item['model']
    with pytest.raises(RuntimeError,match='fresh output directory'):
        runner.prepare_subscriptions()


def test_replacement_refuses_active_predecessor(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    path=predecessor(tmp_path)
    old=json.loads(path.read_text());old['status']='running';path.write_text(json.dumps(old))
    monkeypatch.setattr(runner,'ROOT',tmp_path/'outputs/new')
    with pytest.raises(RuntimeError,match='must be stopped'):
        runner.prepare_subscriptions()


def test_replacement_refuses_unexpected_attempt_budget(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    path=predecessor(tmp_path)
    old=json.loads(path.read_text())
    next(x for x in old['runs'] if x['status']=='prepared')['started_unix']=1
    path.write_text(json.dumps(old))
    monkeypatch.setattr(runner,'ROOT',tmp_path/'outputs/new')
    with pytest.raises(RuntimeError,match='Unexpected prior attempt count'):
        runner.prepare_subscriptions()
