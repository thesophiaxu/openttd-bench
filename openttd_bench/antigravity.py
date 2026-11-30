"""Faithful archival export of official Antigravity stream-json, not private state.

All emitted bytes/records (including unknown/non-JSON events and error tails) are
retained. Normalized steps are only a view; hidden server-side thinking/subagent
state that the official stream does not expose is not invented.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path


def parse_stream(raw: str) -> list[dict]:
    records=[]
    for line in raw.splitlines():
        if not line.strip():continue
        try:r=json.loads(line)
        except ValueError:r={'_unparsed_line':line}
        if not isinstance(r,dict):r={'_non_object_record':r}
        records.append(r)
    return records


def native_trajectory(directory: Path, prime_doc: dict) -> dict:
    from openttd_bench.atif import VERSION,step,finish,usage_metrics,add_result
    files=sorted(directory.glob('agy-exec-*.jsonl'))
    if not files:raise ValueError('Missing Antigravity native stream')
    artifacts=[];records=[]
    for p in files:
        if p.is_symlink():raise ValueError('Linked native stream')
        raw=p.read_text();records.extend(parse_stream(raw))
        artifacts.append({'path':str(p.resolve()),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'content':raw})
    prompt_file=directory/'task-prompt.md'
    if prompt_file.is_symlink():raise ValueError('Linked native prompt')
    prompt=prompt_file.read_text()
    artifacts.append({'path':str(prompt_file.resolve()),'sha256':hashlib.sha256(prompt_file.read_bytes()).hexdigest(),'content':prompt})
    init=next((r for r in records if r.get('event')=='init'),{})
    cid=init.get('conversation_id') or prime_doc['session_id']
    agent=dict(prime_doc['agent']);agent['model_name']=init.get('init',{}).get('model') or agent.get('model_name')
    doc={'schema_version':VERSION,'trajectory_id':prime_doc['trajectory_id'],'session_id':cid,'agent':agent,
         'steps':[step('user',prompt)],'extra':{'benchmark':prime_doc['extra']['benchmark'],
         'episode':prime_doc['extra']['episode'],'prime_source':prime_doc['extra']['source'],
         'source':{'format':'antigravity-stream-json','records':records,'artifacts':artifacts},
         'evidence_scope':'Official emitted stream only; no claim to hidden server-side thoughts or subagent state.'}}
    slots={}
    for n,r in enumerate(records):
        u=r.get('step_update') or {}
        if not u:continue
        # Unknown/secondary conversation records remain in source; do not invent
        # parent links or flatten a server-side subagent graph into the root.
        if u.get('conversation_id') not in (None,cid):continue
        key=u.get('step_index')
        kind=u.get('step_type')
        if kind=='user_input':continue
        if key not in slots:
            s=step('agent','',extra={'native_step_index':key,'native_record_indices':[]})
            doc['steps'].append(s);slots[key]=s
        s=slots[key];s['extra']['native_record_indices'].append(n)
        if u.get('text_delta'):s['message']+=u['text_delta']
        if u.get('usage'):s['metrics']=usage_metrics(u['usage'])
        if kind=='tool':
            info=u.get('tool_info') or {};call_id=f'{cid}:{key}'
            s['tool_calls']=[{'tool_call_id':call_id,'function_name':info.get('name') or u.get('tool_name','tool'),
                              'arguments':info.get('parameters') or {}}]
            if u.get('state')=='DONE' and 'output' in info:
                # Repeated DONE events update the view, not duplicate results.
                s.pop('observation',None);add_result(s,info['output'],call_id)
    doc['extra']['native_results']=[r['result'] for r in records if r.get('event')=='result' and 'result' in r]
    return finish(doc)
