"""Drive both clients with the same terminal input and compare the actual requests."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

here = Path(__file__).resolve().parent
from test_paths import rust
blood = here / "habibi-blood"


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"models":[{"name":"demo"},{"name":"other"}]}')

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        latest = req["messages"][-1]
        self.server.seen.append((latest["role"], latest["content"], req["model"]))
        self.send_response(200)
        self.end_headers()
        msg = dict(role="assistant", content="answer " + str(len(self.server.seen)))
        if latest["content"] == "hold":
            self.wfile.write(b'{"message":{"role":"assistant","content":"stream-open\\n"},"done":false}\n')
            self.wfile.flush()
            assert self.server.release.wait(8)
        if latest["content"] == "permission":
            msg.update(content="", tool_calls=[dict(function=dict(name="bash", arguments=dict(command="touch should-not-run")))])
        self.wfile.write(json.dumps(dict(message=msg, done=True)).encode()+b"\n")


def run(exe):
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        server.seen = []
        server.release = threading.Event()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        env = dict(HOME=tmp, PATH="/bin:/usr/bin", TERM="xterm-256color",
                   XDG_CONFIG_HOME=tmp+"/config", XDG_DATA_HOME=tmp+"/data", HABIBI_NO_UPDATE_CHECK="1")

        def tm(*args):
            return subprocess.check_output(["tmux", "-S", tmp+"/tm", "-f", "/dev/null", *args],
                                           text=True, cwd=tmp, env=env)

        def send(*keys):
            tm("send-keys", *keys)

        def see(*tokens):
            end = time.monotonic()+3
            while time.monotonic() < end:
                frame = tm("capture-pane", "-p")
                if all(t in frame for t in tokens):
                    return frame
                time.sleep(.035)
            raise AssertionError((exe, tokens, frame, server.seen))

        args = [str(exe), "--provider", "ollama", "--model", "demo", "--ollama-url",
                f"http://127.0.0.1:{server.server_port}"]
        tm("new-session", "-d", "-x", "120", "-y", "30", shlex.join(args)+"; echo restored; sleep 3")
        try:
            see("Ready")
            send("/")
            see("Manage MCP servers", "Inspect context and tool calls", "Choose a model")
            send("Down", "Tab")
            see("/inspect ")
            send("Enter")
            see("1 Context", "2 Tool calls")
            send("Tab", "a", "q")
            see("Ready")
            send("one", "C-j", "three", "C-a", "two ", "C-f", "C-d", "Enter")
            see("answer 1", "Ready")
            send("ac", "Left", "C-p", "C-n", "b", "Enter")
            see("answer 2", "Ready")
            send("discard", "Left", "C-u", "keep remove", "C-w", "me", "Enter")
            see("answer 3", "Ready")
            send("hold", "Enter")
            see("stream-open")
            send("draft", "C-c", "direction", "Enter")
            see("Queued: 1 steering")
            send("separate", "M-Enter")
            see("1 follow-up")
            send("unfinished")
            see("unfinished")
            server.release.set()
            see("answer 6", "Ready", "unfinished")
            send("C-u", "permission", "Enter")
            see("Approval required")
            send("yn")
            see("Approval required", "yn")
            send("F2")
            see("Proposed tool arguments", "should-not-run")
            send("n")
            see("answer 8", "Ready", "yn")
            assert not Path(tmp, "should-not-run").exists()
            send("C-u", "/set", "Enter")
            see("/settings ")
            send("Enter")
            see("Model ID")
            send("Tab", "C-u", "8", "Tab", "Tab", "Space", "Enter")
            see("Confirm YOLO")
            send("Escape")
            see("Ready")
            send("/model", "Enter")
            see("Model ID")
            send("C-u", "custom", "Enter")
            see("Ready", "custom")
            send("final", "Enter")
            see("answer 9", "Ready")
            send("C-c")
            see("restored")
            assert [t for role, t, _ in server.seen if role == "user"] == [
                "one\ntwo tree", "abc", "keep me", "hold", "direction", "separate", "permission", "final"
            ], server.seen
            return [(role, text if role == "user" else "", model) for role, text, model in server.seen]
        finally:
            server.release.set()
            tm("kill-server")


reference = run(rust)
actual = run(blood)
assert reference == actual, (reference, actual)
print("Rust/Blood tmux: editing, completion, history, live queues, draft retention, F2, settings, model and exit agree")
