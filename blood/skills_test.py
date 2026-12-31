import http.server,json,subprocess,tempfile,threading
from pathlib import Path
binary=Path(__file__).resolve().parent/'habibi-blood'
requests=[]
class Provider(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        req=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        requests.append(req)
        msg=dict(role='assistant',content='done')
        if len(requests)==1:
            if mode=='swap':file.write_text(file.read_text().replace('Review code','New metadata'))
            msg.update(content='',tool_calls=[dict(function=dict(name='load_skill',arguments=dict(name=n))) for n in ['demo','../demo','linked']])
        self.send_response(200);self.end_headers();self.wfile.write(json.dumps(dict(message=msg,done=True)).encode()+b'\n')
with tempfile.TemporaryDirectory() as d,http.server.HTTPServer(('127.0.0.1',0),Provider) as server:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    root=Path(d,'.agents/skills');file=root/'demo/SKILL.md';file.parent.mkdir(parents=True)
    (root/'linked').mkdir();(root/'linked/SKILL.md').symlink_to(Path(d,'external'))
    Path(d,'external').write_text('---\nname: linked\ndescription: hidden\n---\noutside')
    for mode in ['deny','allow','swap']:
        file.write_text('---\nname: "demo"\ndescription: Review code\n---\nBODY_MARKER')
        requests.clear()
        subprocess.run([binary,'--ollama-url',f'http://127.0.0.1:{server.server_port}','-p','test']+([] if mode=='deny' else ['--yolo']),cwd=d,timeout=8,check=True)
        first,last=requests
        assert 'Review code' in str(first) and 'BODY_MARKER' not in str(first) and 'hidden' not in str(first),first
        assert any(t['function']['name']=='load_skill' for t in first['tools'])
        results=[m['content'] for m in last['messages'] if m['role']=='tool']
        assert len(results)==3 and ('BODY_MARKER' in results[0])==(mode=='allow') and 'outside' not in str(last),results
        assert all(s.startswith('Denied' if mode=='deny' else 'Invalid') for s in results[1:])
    print('Skill catalog, denial, approved load, stale metadata, traversal and symlink checks passed')
