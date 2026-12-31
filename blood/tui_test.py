import subprocess,tempfile,time,json,threading,http.server,os
from pathlib import Path
exe=Path(__file__).resolve().parent/'habibi-blood'
release=threading.Event()
class Server(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        self.send_response(200);self.end_headers()
        for chunk in ['line\n'*40+'scroll marker\n','complete']:
            self.wfile.write(json.dumps(dict(message=dict(role='assistant',content=chunk),done=chunk=='complete')).encode()+b'\n');release.wait(5)
with tempfile.TemporaryDirectory() as d,http.server.HTTPServer(('127.0.0.1',0),Server) as srv:
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    def tm(*args):return subprocess.check_output(['tmux','-S',d+'/tm','-f','/dev/null',*args],text=True,cwd=d)
    def see(token):
        for _ in range(80):
            out=tm('capture-pane','-p')
            if token in out:return out.splitlines()
            time.sleep(.04)
        raise AssertionError(out)
    tm('new-session','-d','-x','80','-y','16',f'echo original; HOME={d} XDG_CONFIG_HOME={d}/config {exe} --ephemeral --no-mcp --ollama-url http://127.0.0.1:{srv.server_port}; echo restored; sleep 5')
    try:
        assert 'ollama' in see('Ready')[0]
        tm('send-keys','hello','Enter');rows=see('scroll marker');assert 'ollama' in rows[0] and 'Responding' in rows[-5] and 'Esc/Ctrl-C cancel' in rows[-2],rows
        tm('send-keys','draft','PageUp');rows=see('↑ 10');assert 'draft' in rows[-4] and 'scroll marker' not in str(rows)
        release.set();rows=see('Ready');assert 'complete' not in str(rows) and 'draft' in rows[-4]
        tm('send-keys','PageDown','PageDown');assert 'draft' in see('complete')[-4]
        tm('resize-window','-x','55','-y','12');time.sleep(.4);rows=see('draft');assert 'ollama' in rows[0] and 'draft' in rows[-4] and 'complete' in str(rows),rows
        tm('send-keys','C-j','next','C-j','last');rows=see('last');assert 'draft' in rows[-6] and 'next' in rows[-5] and 'last' in rows[-4]
        tm('send-keys','C-u','/quit','Enter');rows=see('restored');assert 'original' in str(rows) and 'Ready' not in str(rows)
        print('tmux: pinned header, scrolling, status, review, resize, draft and screen restore passed')
    finally:release.set();tm('kill-server')
