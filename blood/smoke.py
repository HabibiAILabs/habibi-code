import http.server as http, json, threading, subprocess, tempfile
from pathlib import Path
from test_paths import magick
binary=Path(__file__).resolve().parent/'habibi-blood'
seen=[]
class Fixture(http.BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_POST(self):
        msgs=json.loads(self.rfile.read(int(self.headers['Content-Length'])))['messages']
        seen.append(msgs)
        msg=dict(role='assistant',content=' done 界 ')
        if msgs[-1]["content"]=="mcp":
            msg["tool_calls"]=[dict(function=dict(name="mcp_list",arguments={})),dict(function=dict(name="mcp_call",arguments=dict(tool="echo",json=json.dumps({"n":42}))))]
        if msgs[-1]['content']=='tools':
            msg['content']=''
            msg['tool_calls']=[dict(function=dict(name=n,arguments=a)) for n,a in [
             ('write',dict(path='file',content='hello')),('edit',dict(path='file',old_text='hello',new_text='bye')),('read',dict(path='file')),('bash',dict(command='cat file'))]]
        body=(json.dumps(dict(message=msg,done=True),ensure_ascii=False)+'\n').encode()
        self.send_response(200); self.end_headers(); self.wfile.write(body)
with tempfile.TemporaryDirectory() as tmp, http.HTTPServer(('127.0.0.1',0),Fixture) as server:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    def run(*args,stdin=''):
        p=subprocess.run([binary,'--ollama-url',f'http://127.0.0.1:{server.server_port}',*args],cwd=tmp,input=stdin,text=True,capture_output=True,timeout=5)
        assert p.returncode==0,(p.stdout,p.stderr)
        return p.stdout
    run('-p','tools'); assert all(x['content'].startswith('Denied') for x in seen[-1][-4:])
    assert not Path(tmp,'file').exists()
    assert run('--session','s.bloodlog','--yolo','-p','tools')==' done 界 \n'
    assert seen[-1][-2]['content']=='1: bye\n' and 'bye' in seen[-1][-1]['content'],seen[-1]
    p=subprocess.Popen([binary,'--ollama-url',f'http://127.0.0.1:{server.server_port}','--resume','s.bloodlog','--rpc'],cwd=tmp,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        p.stdin.write('{"id":1,"method":"status"}\n{"id":2,"method":"prompt","params":{"text":"again"}}\n');p.stdin.flush()
        events=[]
        while not events or events[-1].get('event')!='idle':events.append(json.loads(p.stdout.readline()))
        result=p.communicate('{"id":3,"method":"shutdown"}\n',timeout=5)[0]
        events.append(json.loads(result))
    finally:p.kill();p.wait()
    assert [x.get('event',x.get('id')) for x in events]==['ready',1,2,'run_started','text_delta','run_finished','idle',3],result
    assert events[4]['text']==' done 界 '
    assert seen[-1][:-2]==seen[-2]
    print('tool denial, write/edit/read/bash, session replay and RPC passed')
    Path(tmp,'AGENTS.md').write_text('fixture-context')
    run('--agents','-p','test')
    assert 'fixture-context' in seen[-1][1]['content']
    import base64
    for ext in ['png','jpg','webp','gif']:
        subprocess.run([magick,'-size','24x24','xc:teal','fixture.'+ext],cwd=tmp,check=True)
        result=run(stdin='/send fixture.'+ext+'\n/quit\n')
        assert 'done' in result,(ext,result)
        assert base64.b64decode(seen[-1][-1]['images'][0]).startswith(b'\x89PNG')
    print('vision input: PNG, JPEG, WebP and GIF passed')
    mcp=Path(tmp,'server');mcp.write_text('''#!/usr/bin/env python3
import sys,json
for line in sys.stdin:
    req=json.loads(line)
    if 'id' not in req:continue
    method=req['method']
    if method=='initialize':result=dict(protocolVersion='2025-06-18')
    elif method=='tools/list':result=dict(tools=[dict(name='echo')])
    else:result=dict(content=[dict(type='text',text=str(req['params']['arguments']['n']))])
    print(json.dumps(dict(jsonrpc='2.0',id=req['id'],result=result)),flush=True)
''');mcp.chmod(0o700)
    run('--mcp-stdio',str(mcp),'-p','mcp');assert 'Denied' in seen[-1][-1]['content']
    run('--mcp-stdio',str(mcp),'--yolo','-p','mcp');assert 'echo' in seen[-1][-2]['content'] and '42' in seen[-1][-1]['content'],seen[-1]
    print('MCP deny/list/call passed')
    import select
    p=subprocess.Popen([binary,'--rpc','--prompt','tools','--ollama-url',f'http://127.0.0.1:{server.server_port}'],cwd=tmp,env=dict(__import__('os').environ,XDG_DATA_HOME=tmp),stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=0)
    def next_msg():
        assert select.select([p.stdout],[],[],4)[0]
        return json.loads(p.stdout.readline())
    try:
        ready=next_msg()
        assert ready['event']=='ready' and next_msg()['event']=='run_started'
        import socket
        def control(method,**params):
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(3);client.connect(ready['socket'])
                client.sendall(json.dumps(dict(id=44,method=method,params=params)).encode()+b'\n')
                return json.loads(client.makefile('rb').readline())
        for i in range(4):
            event=next_msg(); assert event['event']=='permission'
            key=event['call']['id']
            if i>=2:
                status=control('status')['result']
                assert status['busy'] and status['pending_approvals']==[key]
                assert 'error' in control('approve',call_id='expired',allow=True)
                assert control('approve',call_id=key,allow=i==2)['result']['accepted']
            else:
                p.stdin.write((json.dumps(dict(id=i,method='approve',params=dict(call_id=key,allow=i==2)))+'\n').encode())
                assert next_msg()['result']['accepted']
            assert next_msg()['event']=='tool_started'
            finished=next_msg();assert finished['call_id']==key and finished['is_error']==(i!=2)
        assert next_msg()['event']=='text_delta' and next_msg()['event']=='run_finished' and next_msg()['event']=='idle'
        assert control('prompt',text='tools')['result']['accepted']
        assert next_msg()['event']=='run_started' and next_msg()['event']=='permission'
        assert control('stop')['result']['accepted']
        assert next_msg()['cancelled'] and next_msg()['cancelled']
        assert not control('status')['result']['busy']
        p.stdin.write(b'{"id":9,"method":"shutdown"}\n');assert next_msg()['id']==9
        assert p.wait(2)==0
        print('RPC approved read and denied write, edit and shell')
    finally:
        p.kill();p.wait()
