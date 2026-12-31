import os, pty, tempfile, subprocess, select, base64, re, struct, zlib
from pathlib import Path
binary=Path(__file__).resolve().parent/'habibi-blood'
def chunk(tag,data):return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
with tempfile.TemporaryDirectory() as tmp:
    png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',64,64,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b''.join(b'\0'+os.urandom(192) for _ in range(64))))+chunk(b'IEND',b'')
    Path(tmp,'test.png').write_bytes(png)
    m,s=pty.openpty()
    p=subprocess.Popen([binary],cwd=tmp,stdin=s,stdout=s,stderr=s)
    os.close(s);startup=b''
    while b'\x1b[?2004h' not in startup:
        assert select.select([m],[],[],4)[0]
        startup+=os.read(m,65536)
    os.write(m,b'/image test.png\r/quit\r');out=b''
    while select.select([m],[],[],3)[0]:
        try: b=os.read(m,65536)
        except OSError: break
        if not b:break
        out+=b
    os.close(m);assert p.wait(2)==0,out[:200]
    packets=re.findall(rb'\x1b_G([^;]+);([^\x1b]+)\x1b\\',out)
    assert len(packets)>1 and packets[0][0].startswith(b'a=T,f=100') and packets[-1][0]==b'm=0',out[:200]
    assert base64.b64decode(b''.join(b for _,b in packets),validate=True)==png
    print('PTY: exact multi-packet PNG round trip')
