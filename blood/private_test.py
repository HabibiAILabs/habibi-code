"""Only synthetic fixture values are used. Inspect both the wire and the journal."""
import http.server
import json
import os
from pathlib import Path
import pty
import select
import subprocess
import tempfile
import termios
import threading


from test_paths import assert_restored, terminal_state, habibi as exe
seen = []
marker = "fixture-never-log-界"


class Fixture(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        seen.append(request)
        latest = request["messages"][-1]["content"]
        message = dict(role="assistant", content="done")
        calls = []
        if latest == "private":
            calls.append(("request_secret", dict(name="TOKEN", reason="test")))
        if latest == "capture":
            calls.extend([
                ("capture_secret", dict(name="TOKEN", command="cat fixture")),
                ("capture_secret", dict(name="SECOND", command="cat fixture >&2; cat fixture; exit 2")),
                ("capture_secret", dict(name="TOKEN", command="touch replaced")),
            ])
        if calls:
            calls.extend([
                ("secure_exec", dict(command='printf "hello %s" "$TOKEN"; printf "%s" "$TOKEN" >&2',
                                     secrets=["TOKEN"])),
                ("secure_exec", dict(command="cat fixture", secrets=[])),
            ])
            message.update(content="", tool_calls=[dict(function=dict(name=k, arguments=v)) for k, v in calls])
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(message=message, done=True)).encode() + b"\n")


with tempfile.TemporaryDirectory() as tmp, http.server.HTTPServer(("127.0.0.1", 0), Fixture) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = Path(tmp)
    (root / "fixture").write_text(marker + "\r\n")
    args = [exe, "--provider", "ollama", "--ollama-url", f"http://127.0.0.1:{server.server_port}", "--yolo"]
    env = dict(PATH="/usr/bin:/bin", HOME=tmp)
    proc = subprocess.run([*args, "--session", "capture.jsonl"], env=env, cwd=root, text=True,
                          input="capture\n/secret list\n/secret clear TOKEN\n/secret\n/quit\n",
                          timeout=8, check=True, capture_output=True)
    assert not (root / "replaced").exists()
    assert "Stored names: TOKEN" in proc.stdout and "No secrets stored" in proc.stdout
    assert marker not in proc.stdout + proc.stderr
    master, slave = pty.openpty()
    initial = terminal_state(slave)
    child = subprocess.Popen([*args, "--session", "entry.jsonl"], env=env, cwd=root,
                             stdin=slave, stdout=slave, stderr=slave)

    def until(token):
        output = b""
        while token not in output:
            assert select.select([master], [], [], 5)[0], output[-400:]
            output += os.read(master, 65536)
        assert marker.encode() not in output
        return output

    try:
        ready = b"\x1b[?2004h"
        until(ready)
        os.write(master, b"private\r")
        until(b"Esc to cancel: ")
        os.write(master, marker.encode() + b"\r")
        assert b"done" in until(ready)
        os.write(master, b"/secret list\r")
        assert b"Stored names: TOKEN" in until(ready)
        os.write(master, b"/quit\r")
        assert child.wait(3) == 0
        assert_restored(slave, initial)
    finally:
        child.kill()
        child.wait()
        os.close(master)
        os.close(slave)
    assert len(seen) == 4 and marker not in str(seen)
    for req in seen[1::2]:
        results = req["messages"]
        assert json.loads(results[-2]["content"]) == dict(exitCode=0, stdout="hello [REDACTED]", stderr="[REDACTED]")
        assert "[REDACTED]" in results[-1]["content"]
    for path in root.glob("*.jsonl"):
        assert marker not in path.read_text()
    print("Private input, capture, no overwrite, redaction, list/clear, journal and terminal restoration passed")
