"""Run the Rust project's MCP protocol fixture directly against the Blood client."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import tempfile
import threading

root = Path(__file__).resolve().parent
fixture = root.parent / "crates/libhabibi/src/mcp/fixture.py"
requests = []


class Ollama(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        requests.append({tool["function"]["name"] for tool in req["tools"]})
        last = req["messages"][-1]
        msg = dict(role="assistant", content="done")
        if last["role"] == "user":
            text = last["content"]
            args = {"state": int(text)} if text.isnumeric() else {"command": text}
            msg.update(content="", tool_calls=[dict(function=dict(name="mcp__peer__control", arguments=args))])
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(message=msg, done=True)).encode() + b"\n")


with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Ollama) as model:
    threading.Thread(target=model.serve_forever, daemon=True).start()
    config = Path(tmp) / ".config/habibi/mcp.json"
    config.parent.mkdir(parents=True)
    cmd = [root / "habibi-blood", "--ephemeral", "--yolo", "--ollama-url", f"http://127.0.0.1:{model.server_port}"]

    def run(server, text, all_events=False):
        requests.clear()
        config.write_text(json.dumps(dict(mcpServers={"peer": server}, subscriptions={"peer": dict(
            toolsListChanged=True, resourcesListChanged=True, promptsListChanged=True,
            resourceSubscriptions=["file:///fixture"])} if all_events else {})))
        p = subprocess.run(cmd, cwd=tmp, input=text + "\n/mcp\n/quit\n", env=dict(PATH="/usr/bin:/bin", HOME=tmp),
                           timeout=10, text=True, capture_output=True, check=True)
        return p.stdout

    for transport in ("stdio", "http"):
        marker = Path(tmp, transport)
        args = [str(fixture), transport, "normal", str(marker)]
        http = None
        try:
            if transport == "http":
                http = subprocess.Popen(["/usr/bin/python3", *args], stdout=subprocess.PIPE)
                server = dict(url=f"http://127.0.0.1:{int(http.stdout.readline())}/mcp")
            else:
                server = dict(command="/usr/bin/python3", args=args)
            output = run(server, "1\n4\n/mcp\n3\nevents\nclose", all_events=True)
            assert len(requests) == 10, (transport, requests, output)
            assert "mcp__peer__old" in requests[0] and "mcp__peer__new" in requests[1]
            assert "mcp__peer__new" in requests[3] and "mcp__peer__bad" not in requests[3] and "stale" in output
            assert "mcp__peer__new" not in requests[5]
            assert "closed · 6 notifications" in output, output
        finally:
            if http:
                http.terminate()
                http.wait()
    for mode in ("badack", "beforeack", "unsupported", "normal"):
        marker = Path(tmp, mode)
        output = run(dict(command="/usr/bin/python3", args=[str(fixture), "stdio", mode, str(marker)]), "drop" if mode == "normal" else "1")
        if mode == "unsupported":
            assert "static" in output and len(requests) == 2, output
        elif mode == "normal":
            assert "mcp__peer__new" in requests[-1] and marker.with_suffix(".listens").read_text() == "2", (requests, output)
            assert marker.with_suffix(".closed").read_text() == "cancelled"
        else:
            assert not requests and "discovery failed" in output, output
    print("MCP 2026-07-28 subscriptions, invalid catalogs, closed streams, reconnect and ack ordering passed")
