from pathlib import Path
import tempfile, os, json, subprocess, socket, threading, select, http.server,stat
base=Path(__file__).resolve().parent
from test_paths import magick, rust
blood=base/'habibi-blood'
requests=[]
import base64
vision=True
checks=[]
args_read=dict(path='sample',offset=2,limit=2)
class Provider(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        request=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path=='/api/show':
            checks.append(request['model']);self.send_response(200);self.end_headers();self.wfile.write(json.dumps(dict(capabilities=['vision'] if vision else [])).encode());return
        requests.append(request['messages'])
        msg=dict(role='assistant',content='ack')
        if requests[-1][-1]['content']=='first':
            msg.update(content='',tool_calls=[dict(function=dict(name='read',arguments=args_read))])
        out=json.dumps(dict(message=msg,done=True)).encode()+b'\n'
        self.send_response(200);self.send_header('Content-Length',str(len(out)));self.end_headers();self.wfile.write(out)
with tempfile.TemporaryDirectory() as t, http.server.HTTPServer(('127.0.0.1',0),Provider) as server:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    env=dict(PATH=os.environ['PATH'],HOME=t,XDG_CONFIG_HOME=t+'/config',XDG_DATA_HOME=t+'/data',HABIBI_NO_UPDATE_CHECK='1')
    png=subprocess.check_output([magick,'-size','20x20','xc:red','png:-'])
    Path(t,'sample').write_bytes(png)
    initial=['--provider','ollama','--model','demo','--ollama-url',f'http://127.0.0.1:{server.server_port}']
    def run(exe,args,prompt):
        p=subprocess.Popen([exe,*args,'--rpc','--yolo',*(['--cwd',t] if prompt=='first' else [])],env=env,cwd=base if prompt=='first' else t,stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=0)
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
            assert answer=='ack',answer
            assert rpc('shutdown')['accepted'];assert p.wait(4)==0 and not path.exists()
            return journal,info['session_id']
        finally:p.kill();p.wait()
    for first,second in [(rust,blood),(blood,rust)]:
        path,session=run(first,initial,'first')
        after,other=run(second,['--resume',str(path)],'second')
        assert session==other
        rows=[m for m in requests[-1] if m['role']!='system']
        assert rows[1]['tool_calls'][0]['function']['arguments']==args_read,rows
        assert 'image/png' in rows[2]['content'] and rows[3]['role']=='user'
        assert base64.b64decode(rows[3]['images'][0])==png
        assert checks==['demo','demo'],checks
        checks.clear()
        print(first.name,'->',second.name,'image read and capability checks passed')
    vision=False
    p=subprocess.run([blood,*initial,'--yolo','-p','first'],env=env,cwd=t,capture_output=True,timeout=5)
    assert p.returncode and b'vision support' in p.stdout and requests[-1][-1]['content']=='first'
    print('unsupported model did not receive image')
