"""Official Antigravity CLI, native Google account OAuth, isolated Prime seat.

Capture only the official emitted stream and task prompt, never credential stores,
logs, account state databases, or browser profiles. No API dialect translation.
"""
from __future__ import annotations
import asyncio
import json
import os
import re
import shlex
from pathlib import Path, PurePosixPath

from verifiers.v1 import ModelContext, Runtime, Trace
from pydantic import Field
from openttd_seat import SeatConfig, SeatHarness, SeatPaths
from openttd_seat.seat import CAPTURE_TIMEOUT
from codex_cli.harvest import CAPTURE as BASE_CAPTURE, harvest

VERSION='1.5.17'
ARCHIVE_URL='https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.17-4823843970351104/linux-x64/cli_linux_x64.tar.gz'
ARCHIVE_SHA512='71a967aa16e0ab5d87196bcd6772130bdab55b2fd768cd24d21b1da401ff9f60280b976cad3dc14a2d646233b0eaf8caf87c490eed73044d54550cbb3d8d67d2'
# This release hash is independently checked against the official manifest.
BINARY='/opt/antigravity-cli/agy'
AUTH_REL='.gemini/antigravity-cli/antigravity-oauth-token'
INSTALL=r'''import urllib.request,hashlib,tarfile,io,pathlib,os
url,expected=__RELEASE__
b=urllib.request.urlopen(url,timeout=120).read()
if hashlib.sha512(b).hexdigest()!=expected:raise RuntimeError('Official CLI archive checksum mismatch')
with tarfile.open(fileobj=io.BytesIO(b),mode='r:gz') as t:
 m=t.getmember('antigravity')
 if not m.isfile():raise RuntimeError('Not a regular executable')
 data=t.extractfile(m).read()
p=pathlib.Path('/opt/antigravity-cli/agy');p.parent.mkdir(parents=True,exist_ok=True)
p.write_bytes(data);p.chmod(0o755)
'''

# No model/reasoning/helper overrides except the exact requested main model.
# Secret redaction is downstream of the CLI, so it never changes agent inputs.
LAUNCH=r'''import json,os,pathlib,subprocess,sys
home=pathlib.Path.home();profile=home/'.gemini/antigravity-cli/antigravity-oauth-token'
secret_values=set()
def remember():
 d=json.loads(profile.read_bytes());t=d.get('token') or {}
 for value in [d.get('id_token_email'),t.get('access_token'),t.get('refresh_token')]:
  if isinstance(value,str) and value:secret_values.add(value)
remember()
env=dict(os.environ)
for key in ['GEMINI_API_KEY','GOOGLE_GEMINI_BASE_URL','GOOGLE_API_KEY','AGY_ADC_AUTH']:env.pop(key,None)
prompt=(home/'task-prompt.md').read_text()
command=['/opt/antigravity-cli/agy','--settings','{"modelProvider":""}',
 '--model',os.environ['OPENTTD_AGY_MODEL'],'--dangerously-skip-permissions',
 '--output-format','stream-json','-p',prompt]
p=subprocess.Popen(command,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
index=0;size=0;out=None
try:
 for line in p.stdout:
  try:remember()
  except (OSError,ValueError):pass
  for value in sorted(secret_values,key=len,reverse=True):line=line.replace(value,'[REDACTED]')
  data=line.encode()
  if out is None or size+len(data)>8*1024*1024:
   if out is not None:out.close()
   out=(home/f'agy-exec-{index:06}.jsonl').open('xb');index+=1;size=0
  out.write(data);out.flush();size+=len(data)
  sys.stdout.write(line);sys.stdout.flush()
finally:
 if out is not None:out.close()
sys.exit(p.wait())
'''

_start=BASE_CAPTURE.index('files = []')
_end=BASE_CAPTURE.index('total = 0',_start)
CAPTURE=(BASE_CAPTURE[:_start]+'''files = sorted(home.glob("agy-exec-*.jsonl"))
prompt = home / "task-prompt.md"
if prompt.exists():files.append(prompt)
if len(files)>max_files:raise ValueError("file count limit")
'''+BASE_CAPTURE[_end:])
# Keep complete source bytes, including a truncated last event on abort.
_a=CAPTURE.index('        if data and not data.endswith')
_b=CAPTURE.index('        member = tarfile.TarInfo',_a)
CAPTURE=CAPTURE[:_a]+CAPTURE[_b:]

SUMMARY=r'''import json,pathlib,sys
home=pathlib.Path(sys.argv[1]);models=set();tools=set();records=0;results=[];conversations=set()
for path in sorted(home.glob('agy-exec-*.jsonl')):
 for line in path.read_text().splitlines():
  try:r=json.loads(line)
  except ValueError:continue
  records+=1
  if r.get('event')=='init':
   models.add(r.get('init',{}).get('model'));conversations.add(r.get('conversation_id'))
  s=r.get('step_update') or {}
  if s.get('step_type')=='tool' and s.get('state')=='DONE':tools.add((s.get('conversation_id'),s.get('step_index')))
  if r.get('event')=='result':results.append(r.get('result') or {})
print(json.dumps({'models':sorted(m for m in models if m),'tool_calls':len(tools),'stream_records':records,
 'conversation_ids':sorted(c for c in conversations if c),'result_status':results[-1].get('status') if results else None,
 'usage':results[-1].get('usage') if results else None,'evidence_scope':'official CLI emitted stream, not hidden provider state'}))
'''

def allowed_capture(name: str) -> bool:
    p=PurePosixPath(name)
    return len(p.parts)==1 and (name=='task-prompt.md' or re.fullmatch(r'agy-exec-[0-9]{6}\.jsonl',name) is not None)

class AntigravityHarnessConfig(SeatConfig):
    version: str = Field(default=VERSION,pattern=r'^1\.5\.17$')
    auth_file: str = '~/.gemini/antigravity-cli/antigravity-oauth-token'

class AntigravityHarness(SeatHarness[AntigravityHarnessConfig]):
    APPENDS_SYSTEM_PROMPT=True

    async def setup(self,runtime:Runtime)->None:
        code=INSTALL.replace('__RELEASE__',repr((ARCHIVE_URL,ARCHIVE_SHA512)))
        result=await runtime.run(['python3','-c',code],{})
        if result.exit_code:raise RuntimeError('Verified official Antigravity installation failed')

    def seat_files(self,ctx:ModelContext,paths:SeatPaths,endpoint:str,secret:str)->dict[str,bytes]:
        raw=Path(self.config.auth_file).expanduser().read_bytes();d=json.loads(raw);t=d.get('token') or {}
        if d.get('auth_method')!='consumer' or not t.get('access_token') or not t.get('refresh_token'):
            raise ValueError('Official Google consumer OAuth profile with refresh capability required')
        return {f'{paths.home}/{AUTH_REL}':raw,f'{paths.home}/agy-launch.py':LAUNCH.encode()}

    def seat_env(self,ctx:ModelContext,paths:SeatPaths,endpoint:str,secret:str)->dict[str,str]:
        model=ctx.model.rpartition('/')[2]
        if model not in ('gemini-4-neon','gemini-4-carbon'):raise ValueError('Unqualified Gemini model; no substitution')
        return {'OPENTTD_AGY_MODEL':model}

    def seat_script(self,paths:SeatPaths)->str:
        h=shlex.quote(paths.home);a=shlex.quote(paths.home+'/'+AUTH_REL)
        return (f'set -e; umask 077; chmod 700 {h} {h}/.gemini {h}/.gemini/antigravity-cli; chmod 600 {a}; '
                f'cd {shlex.quote(paths.workdir)} && python3 {h}/agy-launch.py')

    async def session_summary(self,runtime:Runtime,paths:SeatPaths)->dict:
        result=await runtime.run(['python3','-c',SUMMARY,paths.home],{})
        if result.exit_code:raise RuntimeError('Native Antigravity summary failed')
        return json.loads(result.stdout)

    async def cleanup(self,trace:Trace,runtime:Runtime)->None:
        await super().cleanup(trace,runtime)
        summary=trace.info['harness_session']
        if 'native_capture_to' in summary:return
        base=Path(os.environ.get('OPENTTD_RUN_DIR','outputs'))/'raw'/'antigravity'
        try:
            summary['native_capture_to']=await asyncio.wait_for(harvest(runtime,self.paths_for(runtime).home,trace.id,base,
                capture=CAPTURE,allowed=allowed_capture),CAPTURE_TIMEOUT)
        except Exception as exc:summary['harvest_error']=f'native capture failed ({type(exc).__name__})'
