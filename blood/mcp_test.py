"""Two simultaneous managed servers, stdio and Streamable HTTP; no external traffic."""
import http.server
import json
from pathlib import Path
import subprocess
import tempfile
import threading

exe = Path(__file__).resolve().parent / "habibi-blood"
seen, headers = [], []
schema = {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/chat":
            seen.append(req)
            msg = dict(role="assistant", content="answer")
            if req["messages"][-1]["content"] == "start":
                msg.update(content="", tool_calls=[
                    dict(function=dict(name="mcp__local__echo", arguments={"q": "one"})),
                    dict(function=dict(name="mcp__web__echo", arguments={"q": "two"})),
                    dict(function=dict(name="mcp__web__echo", arguments={"q": 42})),
                ])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(dict(message=msg, done=True)).encode() + b"\n")
            return
        method = req["method"]
        headers.append((method, self.headers.get("Mcp-Session-Id"), self.headers.get("Authorization")))
        if method == "server/discover":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(dict(jsonrpc="2.0", id=req["id"], error=dict(code=-32601, message="legacy"))).encode())
            return
        if method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return
        if method == "initialize":
            result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}}
        elif method == "tools/list":
            result = dict(tools=[dict(name="echo", description="remote", inputSchema=schema)])
        else:
            result = dict(content=[], structuredContent=req["params"]["arguments"], isError=True)
        raw = json.dumps(dict(jsonrpc="2.0", id=req["id"], result=result))
        self.send_response(200)
        if method == "initialize":
            self.send_header("Mcp-Session-Id", "local-id")
        if method == "tools/call":
            self.send_header("Content-Type", "text/event-stream")
            raw = "event: message\ndata: " + raw + "\n\n"
        self.end_headers()
        self.wfile.write(raw.encode())


with tempfile.TemporaryDirectory() as tmp, http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    home = Path(tmp)
    script = home / "server"
    script.write_text('''#!/usr/bin/python3
import os,json,sys
assert os.getenv("KEY")=="synthetic" and "SOURCE" not in os.environ and "BEARER" not in os.environ
assert sys.argv[1:] == ["one argument"]
def send(**kw): print(json.dumps(dict(jsonrpc="2.0", **kw)), flush=True)
changed = False
for line in sys.stdin:
    req=json.loads(line)
    method=req["method"]
    with open("trace","a") as f: print(method,file=f)
    if "id" not in req: continue
    if method=="server/discover":
        send(id=req["id"], error={"code":-32601,"message":"legacy"})
        continue
    if method=="initialize": result=dict(protocolVersion="2025-11-25")
    elif method=="tools/list":
        name="other" if req["params"].get("cursor") else ("updated" if changed else "echo")
        result=dict(tools=[dict(name=name,inputSchema={"type":"object"})])
        if name!="other": result["nextCursor"]="page2"
    else:
        send(method="notifications/tools/list_changed")
        changed=True
        result={"content":[{"type":"text","text":req["params"]["arguments"]["q"]}]}
    send(id=req["id"], result=result)
''')
    script.chmod(0o700)
    config = home / ".config/habibi/mcp.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"mcpServers": {
        "local": {"command": str(script), "env_from": {"KEY": "SOURCE"}, "args": ["one argument"]},
        "web": {"url": url + "/mcp", "bearer_token_env": "BEARER"},
        "off": {"command": "/never-run", "disabled": True}
    }}))
    args = [exe, "--session", "test.jsonl", "--ollama-url", url, "--yolo"]
    env = dict(HOME=tmp, PATH="/usr/bin:/bin", SOURCE="synthetic", BEARER="fixture-value")
    result = subprocess.run(args, env=env, cwd=tmp, text=True, capture_output=True, timeout=10,
                            input="/mcp\nstart\n/mcp\n/settings mcp off\nlast\n/quit\n")
    assert result.returncode == 0 and len(seen) == 3, (result, seen)
    assert "local · stdio · 2 tools" in result.stdout and "web · HTTP · 1 tools" in result.stdout, result
    assert headers[:2] == [(method, None, "Bearer fixture-value") for method in ("server/discover", "initialize")]
    assert len(headers) == 5 and all(h[1:] == ("local-id", "Bearer fixture-value") for h in headers[2:])
    assert (home / "trace").read_text().splitlines() == [
        "server/discover", "initialize", "notifications/initialized", "tools/list", "tools/list", "tools/call", "tools/list", "tools/list"
    ]
    catalogs = [{t["function"]["name"]: t["function"] for t in req["tools"]} for req in seen]
    assert catalogs[0]["mcp__web__echo"]["parameters"] == schema
    assert "mcp__local__echo" in catalogs[0] and "mcp__local__updated" in catalogs[1]
    assert "mcp__local__echo" not in catalogs[1] and not any(k.startswith("mcp__") for k in catalogs[2])
    journal = (home / "test.jsonl").read_text()
    assert "fixture-value" not in journal + str(seen) and "synthetic" not in journal + str(seen)
    rows = [json.loads(line)["message"] for line in journal.splitlines() if '"type":"tool_result"' in line]
    assert not rows[0]["is_error"] and rows[1]["is_error"]
    assert json.loads(rows[1]["output"])["structuredContent"] == {"q": "two"}
    assert rows[2]["is_error"] and "schema" in rows[2]["output"]
    def manage(*params):
        return subprocess.run([exe, "mcp", *params], env=env, cwd=home, text=True,
                              capture_output=True, timeout=4, check=True).stdout

    original = json.loads(config.read_text())
    original["subscriptions"] = {"local": {"toolsListChanged": True}, "web": {}}
    config.write_text(json.dumps(original))
    manage("disable", "local")
    assert "local · stdio · disabled" in manage("list")
    assert json.loads(config.read_text())["subscriptions"] == original["subscriptions"]
    manage("enable", "local")
    manage("remove", "web")
    changed = json.loads(config.read_text())
    assert "web" not in changed["subscriptions"] and "web" not in changed["mcpServers"]
    manage("add", "demo", '{"command":"python3","args":["--version"]}')
    assert "demo · stdio" in manage("list") and not config.stat().st_mode & 0o077
    assert len(headers) == 5
    print("Persistent MCP, bearer HTTP/SSE, pagination, list refresh, tool errors and settings passed")
