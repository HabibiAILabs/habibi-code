import tempfile, pty, subprocess, select, os, termios, time
from pathlib import Path
from test_paths import assert_restored, terminal_state, habibi as exe
with tempfile.TemporaryDirectory() as root:
    fake=Path(root,'codex')
    fake.write_text('''#!/usr/bin/env python3
import json, sys
for line in sys.stdin:
    r=json.loads(line); m=r['method']; p=r['params']; tid='01234567-0123-0123-0123-012345678901'
    if 'id' not in r:continue
    result={'account/read':{'account':{'type':'chatgpt'}},'thread/start':{'thread':{'id':tid},'model':'demo'},'mcpServerStatus/list':{'data':[{'name':'fixture'}]}}.get(m,{})
    print(json.dumps(dict(id=r['id'],result=result)),flush=True)
    def event(name,**kw):print(json.dumps(dict(method=name,params=dict(threadId=tid,**kw))),flush=True)
    if m=='turn/start':
        with open('inputs','a') as f:print(json.dumps(p['input'][0]['text']),file=f)
        event('item/started',item={'type':'commandExecution','command':'ls'})
        for d in ['## Ti','tle\\n**Bold**\\n```diff\\n+added\\n```\\n','end']:event('item/agentMessage/delta',delta=d)
        event('turn/diff/updated',diff='+DIFF')
        event('thread/tokenUsage/updated',tokenUsage={'last':{'totalTokens':123}})
    if m in ('turn/start','thread/compact/start'):event('turn/completed',turn={'status':'completed'})
''');fake.chmod(0o700)
    m,s=pty.openpty();initial=terminal_state(s)
    p=subprocess.Popen([exe,'--provider','codex-app'],stdin=s,stdout=s,stderr=s,env=dict(os.environ,PATH=root+':'+os.environ['PATH']),cwd=root)
    def until(token):
        data=b'';end=time.monotonic()+4
        while token not in data:
            assert time.monotonic()<end and select.select([m],[],[],3)[0],data[-500:]
            data+=os.read(m,65536)
        return data
    ready=b'\x1b[?2004h'
    try:
        until(ready)
        for keys,expected in [(b'ac\033[Db',b'80mTitle'),(b'\033[A',b'114m+added'),(b'\033[200~a\nb\033[201~',b'commandExecution'),(b'/diff',b'+DIFF'),(b'/status',b'123 tokens'),(b'/mcp',b'fixture'),(b'/compact',b'compacted'),(b'/undo',b'Files unchanged')]:
            os.write(m,keys+b'\r');out=until(ready);assert expected in out,out
        termios.tcsetwinsize(s,(9,70))
        os.write(m,b'draft\033[5~');frame=until(b'Esc return')
        assert b'\033[?1049h' in frame and b'Preview' in frame and b'added' in frame,frame
        os.write(m,b'\033[H');assert b'abc' in until(b'Esc return')
        os.write(m,b'\t');frame=until(b'Esc return');assert b'Source' in frame and b'## Title' in frame,frame
        termios.tcsetwinsize(s,(12,60));assert b'\033[12;1H' in until(b'Esc return')
        os.write(m,b'\033[6~');until(b'Esc return')
        os.write(m,b'\033');assert b'\033[?1049l' in until(b'draft')
        os.write(m,b'!\r');until(ready)
        os.write(m,b'one\ntwo\033[13;5uthree\r');until(ready)
        os.write(m,b'discard\x03');until(ready)
        os.write(m,b'\x03');assert p.wait(3)==0
        assert_restored(s, initial)
        assert Path(root,'inputs').read_text().splitlines()==['"abc"','"abc"','"a\\nb"', '"draft!"','"one\\ntwo\\nthree"']
        print('PTY editor, history, paste, tool events, Markdown, diff, usage, MCP status, compact, rollback, transcript, resize, draft restoration and termios passed (fixture)')
    finally:
        p.kill();p.wait();os.close(m);os.close(s)
