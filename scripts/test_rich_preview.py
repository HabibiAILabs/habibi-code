#!/usr/bin/env python3
"""PTY verification of Kitty preview payloads and controls; no model/account required.
Set HABIBI_TEST_CHROMIUM=1 to exercise the real HTML renderer too.
"""
import base64
import errno
import fcntl
import json
import os
from pathlib import Path
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import tempfile
import time
import zlib

binary = Path(sys.argv[1] if len(sys.argv) > 1 else 'target/debug/habibi').resolve()
PACKET = re.compile(rb'\x1b_G([^;]*);([^\x1b]*)\x1b\\')

class Terminal:
    def __init__(self, env, cwd, args):
        self.master, slave = pty.openpty()
        self.size(slave, 100, 24)
        self.proc = subprocess.Popen([str(binary), *args], stdin=slave, stdout=slave,
                                     stderr=slave, cwd=cwd, env=env, start_new_session=True)
        os.close(slave)
        self.data = bytearray()

    def size(self, fd, columns, rows):
        import termios
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, columns, columns*9, rows*18))

    def read(self):
        if select.select([self.master], [], [], 0.05)[0]:
            try:
                self.data.extend(os.read(self.master, 65536))
            except OSError as error:
                if error.errno != errno.EIO:
                    raise

    def wait(self, predicate):
        deadline = time.monotonic() + 20
        while not predicate():
            assert time.monotonic() < deadline, f'TUI timeout (exit={self.proc.poll()}): {bytes(self.data[-3000:])!r}'
            self.read()

    def send(self, keys):
        os.write(self.master, keys)

    def image(self, start=0, image_id=0x484142):
        chunks = []
        for header, payload in PACKET.findall(self.data[start:]):
            if b'a=T' in header and f'i={image_id},'.encode() in header:
                chunks = [payload]
            elif b'a=T' in header:
                chunks = []
            elif chunks and b'm=' in header:
                chunks.append(payload)
            if chunks and b'm=0' in header:
                png = base64.b64decode(b''.join(chunks), validate=True)
                assert png.startswith(b'\x89PNG\r\n\x1a\n')
                return png
        return None

    def close(self):
        self.send(b'/quit\r')
        self.wait(lambda: self.proc.poll() is not None)
        assert self.proc.returncode == 0
        os.close(self.master)


def png():
    def chunk(name, data):
        return struct.pack('!I', len(data)) + name + data + struct.pack('!I', zlib.crc32(name+data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!IIBBBBB', 2, 2, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress((b'\0'+b'\xff\0\0'*2)*2)) + chunk(b'IEND', b''))

with tempfile.TemporaryDirectory(prefix='habibi-rich-', dir='/tmp') as tmp:
    root = Path(tmp)
    (root/'runtime').mkdir(mode=0o700)
    (root/'sample.png').write_bytes(png())
    env = {**os.environ, 'HOME': tmp, 'XDG_DATA_HOME': str(root/'data'),
           'XDG_CONFIG_HOME': str(root/'config'), 'XDG_CACHE_HOME': str(root/'cache'),
           'XDG_RUNTIME_DIR': str(root/'runtime'), 'HABIBI_NO_UPDATE_CHECK': '1',
           'HABIBI_NO_PROGRAM_RESUME': '1'}
    terminals = []
    try:
        t = Terminal(env, root, ['--provider', 'ollama'])
        terminals.append(t)
        t.wait(lambda: b'Prompt' in t.data)
        t.close()
        journal = next((root/'data/habibi/sessions').glob('*.jsonl'))
        first = ('```html-render\n<div style="background:green;padding:20px">Preview fixture</div>\n```'
                 if os.environ.get('HABIBI_TEST_CHROMIUM') == '1'
                 else '![First thumbnail](sample.png)')
        source = first + '\n\n![Red square](sample.png)'
        with journal.open('a') as stream:
            stream.write(json.dumps({'record': 'message', 'message': {'type': 'assistant', 'text': source, 'tool_calls': [], 'native': []}})+'\n')
        before = journal.read_text()
        t = Terminal(env, root, ['--resume', str(journal)])
        terminals.append(t)
        t.wait(lambda: b'Prompt' in t.data)
        # No F4 or command: an inline thumbnail must be emitted automatically.
        t.wait(lambda: t.image(image_id=0x484144) is not None)
        inline = t.image(image_id=0x484144)
        assert struct.unpack('!II', inline[16:24])[1] <= 144
        placements = re.findall(rb'\x1b7\x1b\[(\d+);(\d+)H\x1b_Ga=T,[^;]*i=4735300,', t.data)
        assert placements, 'inline graphics must have an explicit screen position'
        row, col = map(int, placements[-1])
        start = len(t.data)
        t.send(f'\x1b[<0;{col};{row}M\x1b[<0;{col};{row}m'.encode())
        t.wait(lambda: t.image(start) is not None)
        assert struct.unpack('!II', t.image()[16:24]) == (882,360)
        start = len(t.data)
        t.send(b'\t')
        t.wait(lambda: b'a=d,d=I' in t.data[start:])
        # Source copy is explicit OSC52 and contains the original Markdown image.
        t.send(b'c')
        t.wait(lambda: b'\x1b]52;c;' in t.data[start:])
        copied = re.search(rb'\x1b\]52;c;([^\x07]*)\x07', t.data[start:]).group(1)
        assert base64.b64decode(copied) == b'![Red square](sample.png)'
        start = len(t.data)
        # Click View in the header to return to the cached preview.
        t.send(b'\x1b[<0;3;1M\x1b[<0;3;1m')
        t.wait(lambda: t.image(start) is not None)
        start = len(t.data)
        t.size(t.master, 80, 20)
        t.proc.send_signal(signal.SIGWINCH)
        t.wait(lambda: t.image(start) is not None)
        assert struct.unpack('!II', t.image(start)[16:24]) == (702,288)
        if os.environ.get('HABIBI_TEST_CHROMIUM') == '1':
            start = len(t.data)
            t.send(b'\x1b')
            time.sleep(0.1)
            t.send(b'/preview\r')
            t.wait(lambda: t.image(start) is not None)
            start = len(t.data)
            t.send(b'\x1b[D')
            t.wait(lambda: t.image(start) is not None)
        start = len(t.data)
        t.send(b'\x1b')
        t.wait(lambda: b'a=d,d=I' in t.data[start:])
        t.close()
        assert journal.read_text() == before, 'preview controls must not modify model history'
        print('Rich preview: automatic inline PNG, click-to-enlarge, source toggle/copy, mouse toggle, resize, cleanup and unchanged journal passed')
    finally:
        for terminal in terminals:
            if terminal.proc.poll() is None:
                terminal.proc.kill()
                terminal.proc.wait()
