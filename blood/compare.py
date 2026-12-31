"""Compare the idle stdin RPC contract against the local release in isolated workspaces."""
from pathlib import Path
from subprocess import Popen, PIPE
import json,tempfile,os,select
here=Path(__file__).resolve().parent
cases=[('status',{}),('steer',dict(text='hi')),('prompt',{}),('prompt',dict(text=' ')),('approve',dict(call_id='expired',allow=True)),('approve',{}),('approve',dict(call_id='expired',allow=1)),('bad',{}),('stop',{}),('shutdown',{})]
def capture(exe):
    with tempfile.TemporaryDirectory() as t:
        env=dict(PATH=os.environ['PATH'],HOME=t,XDG_CONFIG_HOME=t+'/config',XDG_DATA_HOME=t+'/data',HABIBI_NO_UPDATE_CHECK='1')
        p=Popen([exe,'--provider','ollama','--model','demo','--rpc'],env=env,cwd=t,stdin=PIPE,stdout=PIPE,bufsize=0)
        def recv():
            assert select.select([p.stdout],[],[],5)[0]
            return json.loads(p.stdout.readline())
        try:
            first=recv();assert first['event']=='ready'
            session=first.pop('session_id');paths={k:type(first.pop(k)).__name__ for k in ('journal','socket')}
            data=[first]
            for i,(method,params) in enumerate(cases):
                p.stdin.write(json.dumps(dict(id=i,method=method,params=params)).encode()+b'\n')
                r=recv();assert r['id']==i
                if method=='status':
                    assert r['result'].pop('session_id')==session
                    r['result'].pop('socket')
                data.append(r)
            assert p.wait(3)==0
            return data,paths
        finally:
            p.kill();p.wait()
from test_paths import rust
ref,paths=capture(rust)
actual,new=capture(here/'habibi-blood')
print('ready path types: Rust',paths,'Blood',new)
for a,b in zip(ref,actual):
    if a!=b:print('difference',a,b)
assert paths==new=={'journal':'str','socket':'str'}
assert ref==actual
print('matched normalized ready and',len(cases),'idle RPC exchanges')
