"""Offline official-CLI harness, safe capture, lossless emitted-stream export."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from types import SimpleNamespace

import pytest
from antigravity.harness import (AntigravityHarness,AntigravityHarnessConfig,CAPTURE,LAUNCH,allowed_capture)
from openttd_seat import seat_paths
from openttd_bench.antigravity import parse_stream
from openttd_bench.atif import convert_run
from scripts.finalize_ledger_episode import VerificationError,verify_native_sources


def harness(tmp_path):
    p=tmp_path/'native-oauth';p.write_text(json.dumps({'auth_method':'consumer','id_token_email':'private@example.test',
        'token':{'access_token':'fake-access-value','refresh_token':'fake-refresh-value'}}))
    return AntigravityHarness(AntigravityHarnessConfig(id='antigravity',auth_file=str(p)))


def test_native_account_no_proxy_no_effort_override(tmp_path):
    h=harness(tmp_path);ctx=SimpleNamespace(model='google/gemini-4-neon');p=seat_paths()
    files=h.seat_files(ctx,p,'http://proxy','proxy-secret');env=h.seat_env(ctx,p,'http://proxy','proxy-secret')
    assert env=={'OPENTTD_AGY_MODEL':'gemini-4-neon'}
    assert 'proxy-secret' not in str(files) and 'proxy-secret' not in str(env)
    assert '--effort' not in LAUNCH and '--print-timeout' not in LAUNCH
    assert '"modelProvider":""' in LAUNCH and 'GOOGLE_GEMINI_BASE_URL' in LAUNCH
    assert 'chmod 600' in h.seat_script(p)


def test_model_substitution_refused(tmp_path):
    with pytest.raises(ValueError):harness(tmp_path).seat_env(SimpleNamespace(model='google/gemini-4-hydrogen'),seat_paths(),'','')


def test_incomplete_oauth_refused(tmp_path):
    h=harness(tmp_path);Path(h.config.auth_file).write_text('{"auth_method":"consumer","token":{"access_token":"fake"}}')
    with pytest.raises(ValueError):h.seat_files(SimpleNamespace(model='google/gemini-4-neon'),seat_paths(),'','')


@pytest.mark.parametrize('name',['.gemini/antigravity-cli/antigravity-oauth-token','/root/agy-exec-000000.jsonl',
    '../agy-exec-000000.jsonl','agy-exec-bad.jsonl','log/cli.log','conversation.db'])
def test_capture_excludes_credentials_and_other_state(name):
    assert not allowed_capture(name)


def test_capture_keeps_aborted_tail_and_never_auth(tmp_path):
    home=tmp_path/'home';home.mkdir();raw=b'{"event":"init"}\n{"incomplete'
    (home/'agy-exec-000000.jsonl').write_bytes(raw);(home/'task-prompt.md').write_text('task')
    secret=home/'.gemini';secret.mkdir();(secret/'credentials').write_text('SECRET')
    target=tmp_path/'archive.tar'
    subprocess.run([sys.executable,'-c',CAPTURE,str(home),str(target),'64',str(32*1024*1024),str(128*1024*1024),str(130*1024*1024)],check=True)
    with tarfile.open(target) as t:
        assert set(t.getnames())=={'agy-exec-000000.jsonl','task-prompt.md'}
        assert t.extractfile('agy-exec-000000.jsonl').read()==raw


def sample_run(tmp_path):
    run=tmp_path/'run';capture=run/'raw/antigravity/t1';capture.mkdir(parents=True)
    events=[{'event':'init','conversation_id':'c1','init':{'model':'gemini-4-neon'}},
       {'event':'step_update','step_update':{'conversation_id':'c1','step_index':2,'step_type':'tool','state':'ACTIVE','tool_info':{'name':'run_command','parameters':{'CommandLine':'printf MARKER'}}}},
       {'event':'step_update','step_update':{'conversation_id':'c1','step_index':2,'step_type':'tool','state':'DONE','tool_info':{'name':'run_command','parameters':{'CommandLine':'printf MARKER'},'output':'MARKER'}}},
       {'event':'step_update','step_update':{'conversation_id':'c1','step_index':3,'step_type':'agent_response','state':'DONE','text_delta':'READY','usage':{'input_tokens':5,'output_tokens':2,'thinking_tokens':1,'cache_read_tokens':3}}},
       {'event':'new_unknown_event','opaque':{'keep':'everything'}},
       {'event':'result','result':{'status':'SUCCESS','response':'READY'}}]
    (capture/'agy-exec-000000.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in events)+'non-JSON native warning\n')
    (capture/'task-prompt.md').write_text('use shell')
    trace={'id':'t1','agent':{'config':{'model':'google/gemini-4-neon','harness':{'id':'antigravity','version':'1.5.17'}}},'nodes':[],'calls':[],
           'info':{'harness_session':{'native_capture_to':str(capture)}}}
    (run/'traces.jsonl').write_text(json.dumps({'id':'e1','traces':[trace]})+'\n')
    return run,capture,trace,events


def test_atif_retains_every_record_and_binds_tool_results(tmp_path):
    run,capture,trace,events=sample_run(tmp_path);index=convert_run(run)
    doc=json.loads((run/'trajectories'/index['trajectories'][0]['file']).read_text())
    assert doc['extra']['prime_source']['trace']==trace
    records=doc['extra']['source']['records'];assert records[:len(events)]==events
    assert records[-1]=={'_unparsed_line':'non-JSON native warning'}
    tool=next(s for s in doc['steps'] if s.get('tool_calls'))
    assert tool['tool_calls'][0]['arguments']=={'CommandLine':'printf MARKER'}
    assert tool['observation']['results'][0]['content']=='MARKER'
    assert doc['final_metrics']['total_cached_tokens']==3
    verify_native_sources(doc,run)
    (capture/'agy-exec-000000.jsonl').write_text('changed')
    with pytest.raises(VerificationError):verify_native_sources(doc,run)


def test_outside_capture_is_refused(tmp_path):
    run,_,trace,_=sample_run(tmp_path);trace['info']['harness_session']['native_capture_to']=str(tmp_path)
    (run/'traces.jsonl').write_text(json.dumps({'id':'e1','traces':[trace]})+'\n')
    with pytest.raises(ValueError):convert_run(run)


def test_parser_preserves_nonobjects_and_abort_tail():
    assert parse_stream('[]\n{"partial')==[{'_non_object_record':[]},{'_unparsed_line':'{"partial'}]
