"""Control an ordinary -p run over its private socket, including during MCP setup."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import os
import select
import socket
import subprocess
import tempfile
import threading

exe = Path(__file__).resolve().parent / "habibi-blood"
started = threading.Event()
release = threading.Event()
requests = []


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        requests.append(request)
        self.send_response(200)
        self.end_headers()
        if request["messages"][-1]["content"] == "pause":
            started.set()
            release.wait(6)
        self.wfile.write(b'{"message":{"role":"assistant","content":"done"},"done":true}\n')


with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home = Path(tmp)
    env = dict(HOME=tmp, PATH="/bin:/usr/bin")

    def run(prompt, flags, control):
        cmd = [exe, "--ephemeral", "--ollama-url", f"http://127.0.0.1:{server.server_port}", "-p", prompt, *flags]
        p = subprocess.Popen(cmd, cwd=tmp, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            assert select.select([p.stderr], [], [], 4)[0]
            path = p.stderr.readline().decode().strip().removeprefix("Control socket: ")
            assert Path(path).is_socket()

            def rpc(method, **params):
                with socket.socket(socket.AF_UNIX) as conn:
                    conn.settimeout(3)
                    conn.connect(path)
                    conn.sendall(json.dumps(dict(id=1, method=method, params=params)).encode() + b"\n")
                    return json.loads(conn.makefile("rb").readline())["result"]

            control(rpc)
            out, err = p.communicate(timeout=5)
            assert p.returncode == 0 and not Path(path).exists(), (out, err)
            return out
        finally:
            release.set()
            p.kill()
            p.wait()

    config = home / ".config/habibi/mcp.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"mcpServers": {"slow": {"command": "/usr/bin/python3", "args": [
        "-c", 'import sys,os,time;sys.stdin.readline();print(os.getpid(),flush=True,file=open("started","w"));time.sleep(10)'
    ]}}}))

    def steer(rpc):
        assert started.wait(4)
        assert rpc("status")["busy"]
        assert rpc("steer", text="steered")["accepted"]
        release.set()

    assert b"done" in run("pause", ["--no-mcp", "--no-codemode"], steer)
    assert not (home / "started").exists() and requests[-1]["messages"][-1]["content"] == "steered"
    assert all(t["function"]["name"] != "codemode" for t in requests[0]["tools"])

    def cancel(rpc):
        for _ in range(100):
            assert rpc("status")["busy"]
            if (home / "started").exists() and (home / "started").stat().st_size:
                break
        assert rpc("stop")["accepted"]

    assert b"Stopped" in run("cancel", [], cancel)
    assert len(requests) == 2
    assert not Path("/proc", str(int((home / "started").read_text()))).exists()
    assert not list(home.rglob("*.jsonl"))
    print("Headless socket, steering, command-line restrictions, MCP cancellation and cleanup passed")
