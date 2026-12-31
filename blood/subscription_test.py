import tempfile,os,pty,subprocess,termios,select
from pathlib import Path
from test_paths import assert_restored, terminal_state, habibi as exe
with tempfile.TemporaryDirectory() as d:
    fake=Path(d,'codex');fake.write_text(r'''#!/usr/bin/env python3
import json,sys,time
thread='test-thread';turn=''
def send(**kw):print(json.dumps(kw),flush=True)
def event(method,**kw):send(method=method,params=dict(threadId=thread,**kw))
for line in sys.stdin:
    r=json.loads(line);m=r['method'];p=r['params']
    if 'id' not in r:continue
    if m=='turn/start':turn=str(r['id'])
    if m=='turn/steer':
        assert p['threadId']==thread and p['expectedTurnId']==turn
        if p['input'][0]['text']=='reject':send(id=r['id'],error={'code':-1});continue
        assert p['input']==[dict(type='text',text='new direction')]
    send(id=r['id'],result={'account/read':dict(account=dict(type='chatgpt')),'thread/start':dict(thread=dict(id=thread),model='demo'),'turn/start':dict(turn=dict(id=turn))}.get(m,{}))
    if m=='turn/start':
        event('turn/completed',turn=dict(id='old',status='completed'))
        data=json.dumps(dict(method='item/agentMessage/delta',params=dict(threadId=thread,turnId=turn,delta='running now\n')))
        print(data[:20],end='',flush=True);time.sleep(.09);print(data[20:],flush=True)
    if m=='turn/interrupt':
        assert p==dict(threadId=thread,turnId=turn)
        event('turn/completed',turn=dict(id=turn,status='interrupted'))
    if m=='turn/steer':event('turn/completed',turn=dict(id=turn,status='completed'))
''');fake.chmod(0o700)
    m,s=pty.openpty();initial=terminal_state(s)
    proc=subprocess.Popen([exe,'--provider','codex-app'],cwd=d,env=dict(os.environ,PATH=d+':'+os.environ['PATH']),stdin=s,stdout=s,stderr=s)
    def until(token=b'\x1b[?2004h'):
        buf=b''
        while token not in buf:
            assert select.select([m],[],[],4)[0],(buf[-250:],proc.poll())
            buf+=os.read(m,65536)
        return buf
    try:
        until();os.write(m,b'first\r');until(b'running now');os.write(m,b'\x1b');assert b'Stopped' in until()
        os.write(m,b'second\r');until(b'running now')
        for msg in [b'reject',b'new direction']:
            os.write(m,b'\x14');assert b'Steer active' in until();os.write(m,msg+b'\r')
            if msg==b'reject':until(b'Steering rejected')
        assert b'Steering accepted' in until()
        os.write(m,b'/quit\r');assert proc.wait(3)==0
        assert_restored(s, initial)
        print('ChatGPT mock: split frames, stale turn, stop, retry, steering and terminal restoration passed')
    finally:proc.kill();proc.wait();os.close(m);os.close(s)
