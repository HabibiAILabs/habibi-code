"""Verify terminal-only actions, configuration writes and approval boundaries."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

exe = Path(__file__).resolve().parent / "habibi-blood"
release = threading.Event()
seen = []


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"models":[{"name":"demo"},{"name":"other"}]}')

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        seen.append(req)
        latest = req["messages"][-1]["content"]
        self.send_response(200)
        self.end_headers()
        msg = dict(role="assistant", content="done-" + str(len(seen)))
        if latest == "pause":
            self.wfile.write(b'{"message":{"role":"assistant","content":"waiting..."},"done":false}\n')
            self.wfile.flush()
            assert release.wait(10)
        if latest in ("pause", "private"):
            fn = dict(name="bash", arguments=dict(command="touch forbidden"))
            if latest == "private":
                fn = dict(name="request_secret", arguments=dict(name="TOKEN", reason="fixture"))
            msg.update(content="", tool_calls=[dict(function=fn)])
        self.wfile.write(json.dumps(dict(message=msg, done=True)).encode()+b"\n")


with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = dict(HOME=tmp, XDG_CONFIG_HOME=tmp+"/config", XDG_DATA_HOME=tmp+"/data",
               PATH="/usr/bin:/bin", TERM="xterm-256color")
    args = [str(exe), "--ollama-url", f"http://127.0.0.1:{server.server_port}", "--model", "demo"]
    config = Path(tmp, "config/habibi/mcp.json")
    defaults = Path(tmp, "config/habibi-blood/settings.json")
    journal = Path(tmp, "work.jsonl")
    skill = Path(tmp, ".agents/skills/review/SKILL.md")
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: review\ndescription: Review the tests\n---\nUnapproved body")

    def tm(*args):
        return subprocess.check_output(["tmux", "-S", tmp+"/tm", "-f", "/dev/null", *args],
                                       text=True, cwd=tmp, env=env)

    def send(*keys):
        tm("send-keys", *keys)

    def wait(*tokens):
        end = time.monotonic()+4
        while time.monotonic() < end:
            frame = tm("capture-pane", "-p")
            assert "test-private-value" not in frame
            if all(t in frame for t in tokens):
                return frame
            time.sleep(.04)
        raise AssertionError((tokens, frame))

    tm("new-session", "-d", "-x", "115", "-y", "28", shlex.join(args+["--session", str(journal)])+"; echo exited; sleep 2")
    try:
        wait("Ready")
        send("/mcp", "Enter")
        wait("MCP servers")
        send("n", "fixture", "Tab", "Tab", "Space", "Tab", "/usr/bin/false", "F3", "one", "F4", "TEST", "Tab", "SOURCE", "Enter")
        wait("fixture", "disabled")
        send("s")
        wait("Enter confirms")
        assert not config.exists()
        send("Enter")
        wait("configuration saved")
        assert json.loads(config.read_text())["mcpServers"]["fixture"] == dict(
            command="/usr/bin/false", disabled=True, args=["one"], env_from={"TEST": "SOURCE"})
        send("/mcp", "Enter", "e", "F2", "Tab", "Tab", "https://example.org/mcp", "Enter")
        wait("fixture", "HTTP")
        send("Escape")
        wait("Ready")
        assert "url" not in config.read_text()
        send("/rev")
        wait("/skill:review", "Review the tests")
        send("Enter", "try it", "Enter")
        wait("done-1", "Ready")
        assert "Use the review skill" in seen[-1]["messages"][-1]["content"] and "Unapproved body" not in str(seen)
        send("/model", "Enter")
        wait("Model ID")
        send("C-n")
        wait("Model ID: other")
        send("Enter")
        wait("Ready", "ollama / other")
        send("pause", "Enter")
        wait("waiting...")
        send("/inspect", "Enter")
        wait("1 Context", "Budget usage")
        send("q", "/secret", "Enter")
        wait("Private secrets", "No secrets stored")
        send("Escape")
        wait("Responding")
        send("/settings", "Enter")
        wait("Tool permissions: Ask")
        send("Tab", "Tab", "Tab", "Space", "Enter")
        wait("Confirm YOLO")
        send("Enter")
        wait("Settings queued")
        release.set()
        wait("Approval required")
        send("F2")
        wait("Proposed tool arguments")
        send("F2", "C-n")
        wait("done-3", "Ready", "YOLO: ALL")
        assert not Path(tmp, "forbidden").exists()
        assert json.loads(defaults.read_text())["preferences"]["yolo"]
        send("/inspect", "Enter", "2", "/", "forbidden", "Enter")
        wait("ERROR / DENIED", "ARGUMENTS", "RESULT")
        send("q", "private", "Enter")
        wait("Private input")
        send("discard", "C-u", "test-private-value", "Enter")
        wait("done-5", "Ready")
        send("/secret", "Enter")
        wait("Private secrets", "TOKEN")
        send("d", "y")
        wait("No secrets stored")
        assert "test-private-value" not in str(seen)+journal.read_text()
        send("Escape")
        wait("Ready")
        send("/settings", "Enter", "Tab", "Tab", "Tab", "Space", "Enter")
        wait("Ready")
        assert not json.loads(defaults.read_text())["preferences"]["yolo"]
        other = Path(tmp, "other.jsonl")
        subprocess.run([*args, "--session", str(other)], input=b"/quit\n", capture_output=True,
                       env=env, cwd=tmp, check=True, timeout=5)
        records = other.read_text().splitlines()
        header = json.loads(records[0])
        header["config"]["preferences"]["yolo"] = True
        other.write_text("\n".join([json.dumps(header), *records[1:], json.dumps(dict(
            record="message", message=dict(type="user", text="picker history"))), ""]))
        send("/resume", "Enter")
        wait("Sessions for this folder")
        send("picker")
        wait("picker history")
        send("Enter")
        frame = wait("Ready", "Resumed", "other.jsonl")
        assert "YOLO" not in frame
        send("C-p")
        frame = wait("picker history")
        assert "picker history" in frame.splitlines()[-4], frame
        send("C-u")
        send("/quit", "Enter")
        wait("exited")
    finally:
        release.set()
        tm("kill-server")
    print("MCP draft/save, skill completion, model cycling, deferred YOLO, approval, inspector and private browser passed")
