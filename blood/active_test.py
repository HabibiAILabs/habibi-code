from pathlib import Path
import tempfile, os, json, subprocess, socket, threading, select, http.server,stat
base=Path(__file__).resolve().parent
from test_paths import rust
blood=base/'habibi-blood'
import time
commands={'hold-shell':'(touch running; sleep 1; touch survived) & wait',
          'fail-shell':'printf out; printf err >&2; exit 7',
          'big-shell':"python3 -c 'import sys;print(chr(120)*100000);print(chr(121)*100000,file=sys.stderr)'"}
requests=[]
class Provider(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        request=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        requests.append(request['messages'])
        def chunk(value,done):
            self.wfile.write(json.dumps(dict(message=dict(role='assistant',content=value),done=done)).encode()+b'\n')
            self.wfile.flush()
        if request['messages'][-1]['content']=='fail':
            self.send_response(400);self.end_headers();self.wfile.write(b'{"error":"fixture failure"}');return
        self.send_response(200);self.end_headers()
        name=request['messages'][-1]['content']
        if name in commands:
            call=dict(function=dict(name='bash',arguments=dict(command=commands[name])))
            self.wfile.write(json.dumps(dict(message=dict(role='assistant',content='',tool_calls=[call]),done=True)).encode()+b'\n');return
        if name in gates:
            gate=gates[name]
            chunk('partial',False)
            if not gate.wait(8):return
        chunk('final',True)
with tempfile.TemporaryDirectory() as t, http.server.ThreadingHTTPServer(('127.0.0.1',0),Provider) as server:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    env=dict(PATH=os.environ['PATH'],HOME=t,XDG_CONFIG_HOME=t+'/config',XDG_DATA_HOME=t+'/data',HABIBI_NO_UPDATE_CHECK='1')
    initial=['--provider','ollama','--model','demo','--ollama-url',f'http://127.0.0.1:{server.server_port}']
    def run(exe,args,prompt):
        p=subprocess.Popen([exe,*args,'--rpc'],env=env,cwd=t,stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=0)
        def read():
            assert select.select([p.stdout],[],[],5)[0]
            return json.loads(p.stdout.readline())
        try:
            info=read();assert info['event']=='ready'
            path=Path(info['socket']);journal=Path(info['journal'])
            assert stat.S_ISSOCK(path.stat().st_mode) and not path.parent.stat().st_mode & 0o077
            assert journal.is_file() and not journal.stat().st_mode & 0o077
            def rpc(method,**params):
                with socket.socket(socket.AF_UNIX) as sock:
                    sock.settimeout(4);sock.connect(str(path));sock.sendall(json.dumps(dict(id=10,method=method,params=params)).encode()+b'\n')
                    return json.loads(sock.makefile('rb').readline())['result']
            def until(kind):
                while True:
                    item=read()
                    if item.get('event')==kind:return item
            assert rpc('prompt',text='first')['accepted']
            assert until('text_delta')['text']=='partial'
            request='{"id":"界","method":"status"}\n'.encode()
            p.stdin.write(request[:8])
            assert rpc('status')['busy']
            p.stdin.write(request[8:]+b'{"id":12,"method":"status"}\n')
            for key in ('界',12):
                reply=read();assert reply['id']==key and reply['result']['busy'],reply
            for method,params,error in [('bad',{},'Unknown method: bad'),('prompt',{'text':'no'},'Agent busy; use steer or follow_up'),('approve',{},'Missing call_id'),('approve',{'call_id':'stale'},'allow must be boolean')]:
                p.stdin.write(json.dumps(dict(id=14,method=method,params=params)).encode()+b'\n')
                assert read()=={'id':14,'error':{'message':error}}
            assert rpc('steer',text='redirect')['accepted']
            assert rpc('follow_up',text='next')['accepted']
            assert rpc('status')['queued']==1
            gates['first'].set()
            assert until('steering_applied')['text']=='redirect'
            assert until('idle')['queued']==1
            assert until('idle')['queued']==0
            assert [m['content'] for m in requests[-1] if m['role']!='system']==['first','partialfinal','redirect','final','next']
            assert requests[-1][0]['role']=='system'
            assert rpc('prompt',text='abort')['accepted']
            assert until('text_delta')['text']=='partial'
            assert rpc('stop')['accepted']
            cancelled=until('idle');assert cancelled['cancelled'] and cancelled['error']=='Cancelled'
            print('stream, split UTF-8, socket control, steering, follow-up, cancellation passed')
            assert rpc('prompt',text='fail')['accepted']
            assert until('idle')['error']
            assert rpc('prompt',text='recover')['accepted']
            assert until('text_delta')['text']=='final'
            assert not until('idle')['error']
            print('provider failure recovery passed')
            def start_shell(name):
                assert rpc('prompt',text=name)['accepted']
                call=until('permission')['call'];assert call['arguments']['command']==commands[name]
                assert rpc('approve',call_id=call['id'],allow=True)['accepted']
                until('tool_started')
            start_shell('fail-shell')
            out=until('tool_finished');print(out['is_error'],repr(out['output'][:100]))
            assert out['is_error'] and out['output']=='exit: exit status: 7\nstdout:\nout\nstderr:\nerr'
            assert not until('idle')['error']
            start_shell('big-shell')
            out=until('tool_finished');print(len(out['output']),out['output'].count('[output truncated]'))
            assert not out['is_error'] and out['output']=='exit: exit status: 0\nstdout:\n'+'x'*65536+'\n[output truncated]\nstderr:\n'+'y'*65536+'\n[output truncated]'
            assert not until('idle')['error']
            marker=Path(t,'running');marker.unlink(missing_ok=True)
            start_shell('hold-shell')
            for _ in range(100):
                if marker.exists():break
                time.sleep(.005)
            assert marker.exists() and rpc('status')['busy']
            assert rpc('stop')['accepted'] and until('idle')['cancelled']
            time.sleep(1.1);assert not Path(t,'survived').exists()
            print('shell cancellation stopped descendant')
            assert rpc('shutdown')['accepted'];assert p.wait(4)==0
        finally:
            for g in gates.values():g.set()
            p.kill();p.wait()
    for exe in (rust,blood):
        gates={k:threading.Event() for k in ('first','abort')}
        print(exe.name);run(exe,initial,'first')
    assert requests[0][0]['content']==requests[-1][0]['content']
