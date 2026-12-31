import http.server,threading,os,pty,termios,json,select,subprocess,tempfile,time
from pathlib import Path
from test_paths import assert_exited, assert_restored, terminal_state, habibi as exe
requests=[];release=threading.Event()
class Provider(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        messages=json.loads(self.rfile.read(int(self.headers['Content-Length'])))['messages'];requests.append(messages)
        prompt=messages[-1]['content'];self.send_response(200);self.end_headers()
        msg=dict(role='assistant',content='finished')
        if prompt=='shell':msg.update(content='',tool_calls=[dict(function=dict(name='bash',arguments=dict(command='echo $$ > started; sleep 20; touch late')))])
        if prompt in ['cancel','adjust']:
            self.wfile.write(json.dumps(dict(message=dict(role='assistant',content='working...\n'),done=False)).encode()+b'\n')
            if prompt=='cancel':self.connection.settimeout(4);self.connection.recv(1);return
            release.wait(4)
        self.wfile.write(json.dumps(dict(message=msg,done=True)).encode()+b'\n')
with tempfile.TemporaryDirectory() as d,http.server.ThreadingHTTPServer(('127.0.0.1',0),Provider) as server:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    m,s=pty.openpty();initial=terminal_state(s)
    p=subprocess.Popen([exe,'--ollama-url',f'http://127.0.0.1:{server.server_port}','--yolo','--session','check.bloodlog'],cwd=d,stdin=s,stdout=s,stderr=s)
    def until(token=b'\x1b[?2004h'):
        data=b''
        while token not in data:
            assert select.select([m],[],[],3)[0],(data[-400:],p.poll())
            data+=os.read(m,65536)
        return data
    try:
        until();os.write(m,b'cancel\r');until(b'working...');os.write(m,b'\x1b');assert b'Stopped' in until()
        os.write(m,b'shell\r');started=Path(d,'started')
        for _ in range(200):
            if started.exists() and started.stat().st_size:break
            time.sleep(.01)
        pid=int(started.read_text());os.write(m,b'\x03');assert b'Stopped' in until();assert_exited(pid)
        os.write(m,b'adjust\r');until(b'working...')
        os.write(m,b'/inspect\r');assert b'last model request' in until(b'user: adjust')
        os.write(m,b'/settings turns 7\r');until(b'Queued for the end')
        os.write(m,b'\x14');assert b'Steer next' in until()
        os.write(m,b'focus on tests\r');until(b'Steering queued');release.set();assert b'finished' in until()
        assert requests[-1][-1]==dict(role='user',content='focus on tests'),requests[-1]
        os.write(m,b'/settings\r');assert b'Turns: 7' in until()
        log=Path(d,'check.bloodlog').read_text();assert 'focus on tests' in log and 'cancel' not in log and 'shell' not in log,log
        os.write(m,b'/quit\r');assert p.wait(3)==0
        assert_restored(s, initial)
        print('PTY stop stream, abort shell, journal rollback, steering and tty restoration passed')
    finally:p.kill();p.wait();os.close(m);os.close(s)
