import http.server as http, json, threading, subprocess, tempfile, time, statistics, os
from pathlib import Path
root=Path(__file__).resolve().parent
from test_paths import clients as bins
class Fixture(http.BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def reply(self,body):
        self.send_response(200); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        assert self.path=='/api/tags'
        self.reply(b'{"models":[{"name":"z"},{"name":"a"},{"name":"z"}]}')
    def do_POST(self):
        req=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert self.path=='/api/chat' and req['model']=='fixture' and req['messages'][-1]['content']=='say "hi"'
        self.reply(b''.join(json.dumps(dict(message=dict(role='assistant',content=s),done=i==1)).encode()+b'\n' for i,s in enumerate(['Hi ','界'])))
with tempfile.TemporaryDirectory() as tmp, http.HTTPServer(('127.0.0.1',0),Fixture) as server:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    env=dict(PATH=os.environ['PATH'],HOME=tmp,HABIBI_NO_UPDATE_CHECK='1',XDG_DATA_HOME=tmp+'/data',XDG_CONFIG_HOME=tmp+'/config')
    for args,expected in [(['models','ollama'],'ollama:\n  a\n  z\n'),(['--provider','ollama','--model','fixture','-p','say "hi"'],'Hi 界\n')]:
        samples=[[] for _ in bins]
        for i in range(33):
            for j in range(len(bins)):
                t=time.perf_counter_ns()
                p=subprocess.run([bins[j],*args,'--ollama-url',f'http://127.0.0.1:{server.server_port}'],env=env,cwd=tmp,capture_output=True,timeout=5)
                ms=(time.perf_counter_ns()-t)/1e6
                assert p.returncode==0 and p.stdout.decode()==expected,(bins[j],p.stdout,p.stderr[:300])
                if i>=3: samples[j].append(ms)
        print(args[0], 'median milliseconds:', [(str(b),round(statistics.median(s),3)) for b,s in zip(bins,samples)])
