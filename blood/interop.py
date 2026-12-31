from pathlib import Path
import tempfile, os, json, subprocess, socket, threading, select, http.server,stat
base=Path(__file__).resolve().parent
from test_paths import rust
blood=base/'habibi-blood'
requests=[]
class Provider(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        request=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        requests.append(request['messages'])
        out=json.dumps(dict(message=dict(role='assistant',content='ack-'+request['messages'][-1]['content']),done=True)).encode()+b'\n'
        self.send_response(200);self.send_header('Content-Length',str(len(out)));self.end_headers();self.wfile.write(out)
with tempfile.TemporaryDirectory() as t, http.server.HTTPServer(('127.0.0.1',0),Provider) as server:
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
            assert rpc('status')['socket']==str(path)
            assert rpc('prompt',text=prompt)['accepted']
            answer=''
            while True:
                event=read()
                if event['event']=='text_delta':answer+=event['text']
                if event['event']=='idle':assert not event['error'],event;break
            assert answer=='ack-'+prompt,answer
            assert rpc('shutdown')['accepted'];assert p.wait(4)==0 and not path.exists()
            return journal,info['session_id']
        finally:p.kill();p.wait()
    for first,second in [(rust,blood),(blood,rust)]:
        path,session=run(first,initial,'first')
        after,other=run(second,['--resume',str(path)],'second')
        assert session==other
        assert [m['content'] for m in requests[-1] if m['role']!='system']==['first','ack-first','second'],requests[-1]
        print(first.name,'->',second.name,': socket status, prompt, shutdown, session ID and history passed')
