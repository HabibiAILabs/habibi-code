from pathlib import Path
import tempfile,os,subprocess,threading,http.server,json
root=Path(__file__).resolve().parent
from test_paths import rust
blood=root/'habibi-blood'
seen=[]
started=threading.Event(); release=threading.Event()
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        seen.append(body)
        if body['model']=='hold':
            self.send_response(200);self.end_headers()
            self.wfile.write(b'{"message":{"role":"assistant","content":"private summary"},"done":false}\n');self.wfile.flush()
            started.set();release.wait(8);return
        content='summary' if 'tools' not in body else 'ack'
        data=json.dumps(dict(message=dict(role='assistant',content=content),done=True)).encode()+b'\n'
        self.send_response(200);self.end_headers();self.wfile.write(data)
with tempfile.TemporaryDirectory() as d,http.server.HTTPServer(('127.0.0.1',0),Handler) as server:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    env=dict(PATH=os.environ['PATH'],HOME=d,HABIBI_NO_UPDATE_CHECK='1')
    def run(*args,stdin=''):
        return subprocess.run(args,input=stdin,text=True,cwd=d,env=env,timeout=8,check=True,stdout=subprocess.PIPE).stdout
    output=run(blood,'--ollama-url',f'http://127.0.0.1:{server.server_port}','--session','log.jsonl',stdin='old'*200+'\n/model replacement\n/compact\n/compact\n/quit\n')
    assert 'History unchanged' in output and 'Context compacted' in output,output
    assert sum(json.loads(x)['record']=='compaction' for x in Path(d,'log.jsonl').read_text().splitlines())==1
    for exe in (blood,rust):
        run(exe,'--resume','log.jsonl','-p','new')
        assert seen[-1]['model']=='replacement'
        assert 'summary' in seen[-1]['messages'][1]['content'] and 'oldold' not in str(seen[-1]['messages'])
        print(exe.name,'replays model settings, compacted context and rejects redundant summary')
    run(blood,'--session','auto.jsonl','--ollama-url',f'http://127.0.0.1:{server.server_port}',stdin='old'*3000+'\n/quit\n')
    with Path(d,'auto.jsonl').open('a') as f:
        print(json.dumps(dict(record='settings',model='auto',max_turns=0,max_context_bytes=10000,auto_compact_percent=80)),file=f)
    run(blood,'--resume','auto.jsonl','-p','latest')
    assert 'tools' not in seen[-2] and seen[-1]['messages'][-1]['content']=='latest'
    assert seen[-1]['messages'][1]['content'].endswith('summary') and seen[-1]['model']=='auto'
    print('auto compaction at saved threshold passed')
    with Path(d,'auto.jsonl').open('a') as f:
        print(json.dumps(dict(record='settings',model='hold',max_turns=0,max_context_bytes=10000,auto_compact_percent=80)),file=f)
        print(json.dumps(dict(record='message',message=dict(type='user',text='more'*2200))),file=f)
    original=Path(d,'auto.jsonl').read_bytes()
    proc=subprocess.Popen([blood,'--resume','auto.jsonl','--rpc','-p','later'],cwd=d,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=0)
    try:
        def read():
            import select
            assert select.select([proc.stdout],[],[],3)[0]
            return json.loads(proc.stdout.readline())
        assert [read()['event'] for _ in range(3)]==['ready','run_started','compaction_started']
        assert started.wait(3)
        proc.stdin.write(b'{"id":1,"method":"status"}\n{"id":2,"method":"stop"}\n')
        assert read()['result']['busy'] and read()['result']['accepted']
        assert read()['cancelled'] and read()['cancelled']
        assert Path(d,'auto.jsonl').read_bytes()==original
        proc.stdin.close();assert proc.wait(3)==0
        print('automatic summary cancellation: no leaked deltas, no journal change')
    finally:release.set();proc.kill();proc.wait()
