import fcntl,termios,http.server,threading,tempfile,pty,select,subprocess,os,json,re,base64,struct
from pathlib import Path
from test_paths import magick
binary=Path(__file__).resolve().parent/'habibi-blood'
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        self.send_response(200);self.end_headers()
        chunks=['![red](a.', 'png)\n![remote](https://example.org/a.png)\n![link](symlink.png)\n```html\n![hidden](a.png)\n```\n```html-re','nder\n<div style="background:#00ff00;padding:30px">hello</div>\n``','`\n```html-render\nunfinished']
        for i,c in enumerate(chunks):self.wfile.write(json.dumps(dict(message=dict(role='assistant',content=c),done=i==len(chunks)-1)).encode()+b'\n')
with tempfile.TemporaryDirectory() as d,http.server.HTTPServer(('127.0.0.1',0),Handler) as server:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    subprocess.run([magick,'-size','40x40','xc:red','a.png'],cwd=d,check=True)
    Path(d,'symlink.png').symlink_to('a.png')
    m,s=pty.openpty()
    p=subprocess.Popen([binary,'--ollama-url',f'http://127.0.0.1:{server.server_port}'],cwd=d,stdin=s,stdout=s,stderr=s)
    os.close(s);startup=b''
    while b'\x1b[?2004h' not in startup:
        assert select.select([m],[],[],4)[0]
        startup+=os.read(m,65536)
    def until(token):
        data=b''
        while token not in data:
            assert select.select([m],[],[],20)[0],data[-120:]
            data+=os.read(m,65536)
        return data
    try:
        os.write(m,b'hi\r');out=until(b'\x1b[?2004h')
        Path(d,'a.png').rename(Path(d,'old.png'))
        os.write(m,b'draft\x1b[5~');strip=until(b'Esc return')
        assert b'c=8,r=4,' in strip, "local PNG thumbnail missing"
        assert b'c=13,r=4,' in strip, ("HTML thumbnail missing", re.findall(rb'c=\d+,r=\d+,',strip))
        os.write(m,b'\x1b[<0;18;21M');large=until(b'Esc close')
        assert b'Preview #2' in large and b'c=73,r=22,' in large
        os.write(m,b'\t');assert b'#00ff00' in until(b'Esc close')
        os.write(m,b'\x1b[D');assert b'![red](a.png)' in until(b'Esc close')
        os.write(m,b'\t');assert b'c=44,r=22,' in until(b'Esc close')
        fcntl.ioctl(m,termios.TIOCSWINSZ,struct.pack('HHHH',24,80,800,360))
        assert b'c=33,r=22,' in until(b'Esc close')
        os.write(m,b'\x1b');until(b'Esc return')
        os.write(m,b'\x1b');assert b'\x1b[?1006l' in until(b'draft')
        os.write(m,b'\x15/image old.png\r');until(b'\x1b[?2004h')
        os.write(m,b'\x1b[5~');until(b'Esc return')
        os.write(m,b'g');assert b'Preview #3' in until(b'Esc close')
        os.write(m,b'\t');assert b'/image old.png' in until(b'Esc close')
        os.write(m,b'q');until(b'\x1b[?1049l')
        os.write(m,b'/quit\r');assert p.wait(3)==0
        print('PTY thumbnail clicks, cached enlargement, source toggle, navigation, mouse cleanup and draft passed')
    finally:p.kill();p.wait();os.close(m)
    images=[];data=b''
    for opts,payload in re.findall(rb'\x1b_G([^;]+);([^\x1b]+)\x1b\\',out):
        data+=payload
        if opts.endswith(b'm=0'):images.append(base64.b64decode(data,validate=True));data=b''
    assert len(images)==2,(len(images),out[-200:])
    assert images[0]==Path(d,'old.png').read_bytes()
    assert struct.unpack('>II',images[1][16:24])==(800,480)
    assert subprocess.check_output([magick,'png:-','-crop','1x1+25+25','-depth','8','rgb:-'],input=images[1])==b'\x00\xff\x00'
    print('PTY streamed local PNG + static HTML pixels passed; no preview for remote links, symlinks, code or unfinished fences')
