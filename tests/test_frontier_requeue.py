"""No inference: tail-queue policy and a mocked full controller lifecycle."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import run_frontier_requeue as runner


def plan_fixture(tmp_path):
    root=tmp_path/'outputs/r3';root.mkdir(parents=True)
    runs=[];queue=[]
    for attempt in (1,2):
        for i in range(12):
            key=f'game{i}-a{attempt}';out=root/key;out.mkdir()
            item={'key':key,'matchup':f'game{i}','attempt':attempt,'out':str(out),
                  'config':str(out/'config.toml'),'model':f'model{i%4}',
                  'label':f'game{i}','harness':'claude','version':'test',
                  'status':'prepared' if attempt==1 else 'held'}
            runner.save(out/'manifest.json',item);runs.append(item)
            if attempt==1:queue.append(key)
    plan={'status':'prepared','validated_unix':1,'max_concurrency':6,'max_games':12,
          'max_attempts':24,'max_attempts_per_matchup':2,'runs':runs,'queue':queue,'events':[]}
    return root,plan


def test_failure_is_retained_and_retry_goes_after_original_queue(tmp_path):
    _,plan=plan_fixture(tmp_path);item=plan['runs'][0]
    plan['queue'].pop(0)
    retry=runner.finish_attempt(plan,item,1,1,{'status':'failed','error':'529 overload'})
    assert item['status']=='failed' and item['error']=='529 overload'
    assert retry['status']=='prepared' and retry['retry_of']==item['key']
    assert plan['queue'][-1]==retry['key']
    assert plan['queue'][0]=='game1-a1'
    assert all(r['status']=='prepared' for r in plan['runs'][1:12])


def test_retry_failure_is_exhausted_not_requeued_forever(tmp_path):
    _,plan=plan_fixture(tmp_path);first=plan['runs'][0]
    second=runner.finish_attempt(plan,first,1,1,{'status':'failed'})
    size=len(plan['queue'])
    assert runner.finish_attempt(plan,second,1,1,{'status':'failed'}) is None
    assert len(plan['queue'])==size
    assert runner.summarize(plan)[0]['status']=='failed'


def test_success_does_not_erase_previous_failure(tmp_path):
    _,plan=plan_fixture(tmp_path);first=plan['runs'][0]
    second=runner.finish_attempt(plan,first,1,1,{'status':'failed'})
    runner.finish_attempt(plan,second,0,0,{'status':'complete'})
    assert first['status']=='failed' and second['status']=='complete'
    assert runner.summarize(plan)[0]['successful_attempt']==second['key']


def test_success_does_not_schedule_unnecessary_retry(tmp_path):
    _,plan=plan_fixture(tmp_path)
    assert runner.finish_attempt(plan,plan['runs'][0],0,0,{'status':'complete_with_caveat'}) is None
    assert plan['runs'][12]['status']=='not_needed'


def test_nonzero_process_cannot_be_marked_success(tmp_path):
    _,plan=plan_fixture(tmp_path)
    runner.finish_attempt(plan,plan['runs'][0],130,0,{'status':'complete'})
    assert plan['runs'][0]['status']=='failed'


def test_duplicate_retry_activation_refused(tmp_path):
    _,plan=plan_fixture(tmp_path);first=plan['runs'][0]
    runner.finish_attempt(plan,first,1,1,{'status':'failed'})
    with pytest.raises(RuntimeError,match='already activated'):
        runner.finish_attempt(plan,first,1,1,{'status':'failed'})


def test_mocked_controller_does_not_cancel_siblings_and_launches_retry_last(tmp_path,monkeypatch):
    root,plan=plan_fixture(tmp_path);monkeypatch.chdir(tmp_path)
    runner.save(root/'series.json',plan);runner.save(root/'source-sha256.json',{})
    runner.save(root/'subscription-preflight.json',{'status':'passed',
        'tests':[{'model':f'model{i}','ok':True} for i in range(4)],'delete_response':{'success':True}})
    launched=[];kills=[];running=set();high_water=[0]
    class FakeProc:
        def __init__(self,key):self.key=key;self.pid=100+len(launched);self.done=False
        def poll(self):
            if not self.done:
                running.remove(self.key);self.done=True
            return 1 if self.key=='game0-a1' else 0
    def popen(command,**kwargs):
        if 'scripts/watch_run.py' in command:return SimpleNamespace(pid=900)
        key=Path(command[3]).name
        launched.append(key);running.add(key);high_water[0]=max(high_water[0],len(running))
        return FakeProc(key)
    def finalize(command,**kwargs):
        out=Path(command[2]);code=int(command[3]);m=json.loads((out/'manifest.json').read_text())
        m['status']='failed' if code else 'complete';runner.save(out/'manifest.json',m)
        return SimpleNamespace(returncode=1 if code else 0)
    monkeypatch.setattr(runner.subprocess,'Popen',popen)
    monkeypatch.setattr(runner.subprocess,'run',finalize)
    monkeypatch.setattr(runner,'post',lambda *a:None)
    monkeypatch.setattr(runner.time,'sleep',lambda *a:None)
    monkeypatch.setattr(runner.signal,'signal',lambda *a:None)
    monkeypatch.setattr(runner.os,'killpg',lambda *a:kills.append(a))
    runner.run(root)
    final=json.loads((root/'series.json').read_text())
    assert launched==[f'game{i}-a1' for i in range(12)]+['game0-a2']
    assert high_water[0]==6 and not kills
    assert final['status']=='complete' and final['runs'][0]['status']=='failed'
    assert all(r['status']=='complete' for r in final['matchups'])


def test_stop_file_drains_without_launching(tmp_path,monkeypatch):
    root,plan=plan_fixture(tmp_path);monkeypatch.chdir(tmp_path)
    runner.save(root/'series.json',plan);runner.save(root/'source-sha256.json',{})
    runner.save(root/'subscription-preflight.json',{'status':'passed',
        'tests':[{'model':f'model{i}','ok':True} for i in range(4)],'delete_response':{'success':True}})
    (root/'STOP').touch()
    monkeypatch.setattr(runner,'post',lambda *a:None)
    monkeypatch.setattr(runner.signal,'signal',lambda *a:None)
    monkeypatch.setattr(runner.subprocess,'Popen',lambda *a,**k:pytest.fail('STOP must prevent launch'))
    runner.run(root)
    assert json.loads((root/'series.json').read_text())['status']=='stopped'


def test_final_nine_has_exact_one_shot_authorization():
    pairs=[('anthropic/claude-fable-5.2',303),('anthropic/claude-opus-5.5',303),('openai/gpt-6.2-sol',202)]
    pairs += [(m,s) for m in ('google/gemini-4-neon','google/gemini-4-carbon') for s in (101,202,303)]
    plan={'schema':'frontier-final-nine-v1','max_concurrency':6,'max_games':9,'max_attempts':9,'max_attempts_per_matchup':1,
          'runs':[{'model':m,'seed':s,'attempt':1} for m,s in pairs]}
    runner.check_bounds(plan)
    plan['max_attempts']=18
    with pytest.raises(RuntimeError):runner.check_bounds(plan)
    plan['max_attempts']=9;plan['runs'][0]['seed']=101
    with pytest.raises(RuntimeError):runner.check_bounds(plan)


def test_final_nine_failure_does_not_cancel_or_requeue(tmp_path,monkeypatch):
    root,plan=plan_fixture(tmp_path);monkeypatch.chdir(tmp_path)
    pairs=[('anthropic/claude-fable-5.2',303),('anthropic/claude-opus-5.5',303),('openai/gpt-6.2-sol',202)]
    pairs += [(m,s) for m in ('google/gemini-4-neon','google/gemini-4-carbon') for s in (101,202,303)]
    plan.update(schema='frontier-final-nine-v1',max_games=9,max_attempts=9,max_attempts_per_matchup=1,runs=plan['runs'][:9],queue=plan['queue'][:9])
    for r,(m,s) in zip(plan['runs'],pairs):r.update(model=m,seed=s)
    runner.save(root/'series.json',plan);runner.save(root/'source-sha256.json',{})
    runner.save(root/'subscription-preflight.json',{'status':'passed','tests':[{'model':m,'ok':True} for m in sorted({m for m,s in pairs})],'delete_response':{'success':True}})
    launched=[];kills=[]
    class Proc:
        def __init__(self,key):self.key=key;self.pid=100+len(launched)
        def poll(self):return 1 if self.key=='game0-a1' else 0
    def popen(cmd,**kwargs):
        if 'scripts/watch_run.py' in cmd:return SimpleNamespace(pid=900)
        key=Path(cmd[3]).name;launched.append(key);return Proc(key)
    def finalize(cmd,**kwargs):
        p=Path(cmd[2]);m=json.loads((p/'manifest.json').read_text());m['status']='failed' if int(cmd[3]) else 'complete'
        runner.save(p/'manifest.json',m);return SimpleNamespace(returncode=1 if int(cmd[3]) else 0)
    monkeypatch.setattr(runner.subprocess,'Popen',popen);monkeypatch.setattr(runner.subprocess,'run',finalize)
    monkeypatch.setattr(runner,'post',lambda *a:None);monkeypatch.setattr(runner.time,'sleep',lambda *a:None)
    monkeypatch.setattr(runner.signal,'signal',lambda *a:None);monkeypatch.setattr(runner.os,'killpg',lambda *a:kills.append(a))
    runner.run(root);final=json.loads((root/'series.json').read_text())
    assert launched==[f'game{i}-a1' for i in range(9)] and not kills
    assert final['status']=='complete_with_failures' and final['runs'][0]['status']=='failed'
    assert all(r['status']=='complete' for r in final['runs'][1:])
