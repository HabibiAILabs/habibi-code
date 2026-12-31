"""Inspect signed OSC metadata, terminal control and child environment isolation."""
import base64
import hashlib
import http.server
import json
import os
from pathlib import Path
import pty
import re
import select
import signal
import socket
import subprocess
import tempfile
import termios
import threading
import time

from test_paths import habibi as exe
token = "test-only-terminal-token"
seen = []


class Fixture(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        seen.append(req)
        msg = dict(role="assistant", content="answer")
        if req["messages"][-1]["content"] == "prompt via socket":
            fn = dict(name="bash", arguments={"command": 'test -z "$OSC7577_TOKEN" && echo isolated'})
            msg.update(content="", tool_calls=[dict(function=fn)])
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(message=msg, done=True)).encode() + b"\n")


with tempfile.TemporaryDirectory() as tmp, http.server.HTTPServer(("127.0.0.1", 0), Fixture) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    master, slave = pty.openpty()
    termios.tcsetwinsize(slave, (16, 100))
    journal = Path(tmp, "a b.jsonl")
    env = dict(PATH="/usr/bin:/bin", HOME=tmp, OSC7577_TOKEN=token)
    args = [exe, "--session", journal, "--ollama-url", f"http://127.0.0.1:{server.server_port}"]
    p = subprocess.Popen(args, cwd=tmp, env=env, stdin=slave, stdout=slave, stderr=slave)
    ready = b"\x1b[?2004h"
    all_output = bytearray()
    pending = bytearray()

    def until(marker):
        while marker not in pending:
            assert select.select([master], [], [], 4)[0], pending[-500:]
            pending.extend(os.read(master, 65536))
        end = pending.index(marker) + len(marker)
        data = bytes(pending[:end])
        del pending[:end]
        all_output.extend(data)
        return data

    try:
        until(ready)
        p.send_signal(signal.SIGCONT)
        until(b"7577;")
        os.write(master, b"/sta\t\r")
        path = re.search(rb'Control socket: "([^"]+)"', until(ready))[1].decode()

        def rpc(method, **params):
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(5)
                s.connect(path)
                s.sendall(json.dumps(dict(id=1, method=method, params=params)).encode() + b"\n")
                # Drain repaint bytes while the agent processes the socket.
                # Darwin's PTY buffer can hold less than a full frame.
                deadline = time.monotonic() + 5
                while True:
                    readable = select.select([master, s], [], [], max(0, deadline - time.monotonic()))[0]
                    assert readable, (method, all_output[-500:])
                    if s in readable:
                        break
                    pending.extend(os.read(master, 65536))
                return json.loads(s.makefile("rb").readline())["result"]

        assert not rpc("status")["busy"]
        assert rpc("prompt", text="prompt via socket")["accepted"]
        until(b"Ctrl-N no")
        assert rpc("status")["pending_approvals"]
        os.write(master, b"\x19")
        until(ready)
        assert "isolated" in seen[-1]["messages"][-1]["content"]
        assert rpc("shutdown")["accepted"]
        until(b"\x1b[?1049l")
        assert p.wait(3) == 0
    finally:
        p.kill()
        p.wait()
        os.close(master)
        os.close(slave)
    output = all_output.decode()
    assert token not in output + journal.read_text() + str(seen)
    records = re.findall(r"\x1b\]7577;(.*?):mac=([a-f0-9]{64})\x1b\\", output)
    assert len(records) == 3 and records[-1][0].endswith(":clear=1"), records
    for body, mac in records:
        assert hashlib.sha256(f"{body}:{token}".encode()).hexdigest() == mac
        if ":argv=" in body:
            args = [base64.b64decode(v).decode() for v in body.split(":argv=")[1].split(",")]
            assert args == ["habibi", "--resume", str(journal.resolve())]
    for state in ["idle", "working", "blocked", "done"]:
        assert "7501;state=" + state in output
    print("Terminal metadata, SIGCONT refresh, socket control, approval and token isolation passed")
