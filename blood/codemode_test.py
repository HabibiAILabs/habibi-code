"""Exercise the real embedded VM with synthetic prompts and explicit RPC approvals."""
import http.server
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile
import threading

from test_paths import rust
base = Path(__file__).resolve().parent
seen = []
scripts = {
    "inspect": """
        text([typeof process,typeof require,typeof fetch,typeof tools.codemode]);
        const [a,b] = await Promise.allSettled([tools.read({path:'file'}),
                                                tools.write({path:'blocked',content:'no'})]);
        console.info(a.value.slice(0, 5), b.status, describeTool('read').name);
        return searchTools('read').length;
    """,
    "loop": "while(true){}",
    "overflow": "text('x'.repeat(65537))",
    "missing": "return await new Promise(()=>{})",
    "parallel": """
        const [r,w] = await Promise.all([
          tools.bash({command:'cat rendezvous'}),
          tools.bash({command:'echo concurrent > rendezvous; echo writer'})]);
        return r.includes('concurrent') && w.includes('writer') ? 'parallel-ok' : 'failed';
    """,
}


class Fixture(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        seen.append(req)
        prompt = req["messages"][-1]["content"]
        msg = dict(role="assistant", content="ok")
        if prompt in scripts:
            msg.update(content="", tool_calls=[dict(function=dict(name="codemode", arguments=dict(code=scripts[prompt])))])
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(message=msg, done=True)).encode() + b"\n")


with tempfile.TemporaryDirectory() as tmp, http.server.HTTPServer(("127.0.0.1", 0), Fixture) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = dict(PATH="/usr/bin:/bin", HOME=tmp, HABIBI_NO_UPDATE_CHECK="1")
    Path(tmp, "file").write_text("ok: child result in audit only")
    args = [base / "habibi-blood", "--ollama-url", f"http://127.0.0.1:{server.server_port}"]
    p = subprocess.Popen([*args, "--rpc", "-p", "inspect"], cwd=tmp, env=env, bufsize=0,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    names = []
    try:
        while True:
            assert select.select([p.stdout], [], [], 5)[0]
            event = json.loads(p.stdout.readline())
            if event.get("event") == "ready":
                journal = Path(event["journal"])
            if event.get("event") == "permission":
                call = event["call"]
                names.append(call["name"])
                params = dict(call_id=call["id"], allow=call["name"] != "write")
                p.stdin.write(json.dumps(dict(id=1, method="approve", params=params)).encode() + b"\n")
            if event.get("event") == "idle":
                assert not event["error"], event
                break
        p.stdin.close()
        assert p.wait(3) == 0
    finally:
        p.kill()
        p.wait()
    assert names == ["codemode", "read", "write"], (names, seen[-1]["messages"][-1])
    assert not Path(tmp, "blocked").exists()
    reply = seen[-1]["messages"][-1]["content"]
    assert reply.count("undefined") == 4 and "1: ok rejected read" in reply, reply
    assert "child result in audit only" not in str(seen)
    audit = [json.loads(row) for row in journal.read_text().splitlines() if '"tool_audit"' in row]
    assert len(audit) == 4 and "child result in audit only" in str(audit)
    inspect = subprocess.run([args[0], "--resume", journal], cwd=tmp, env=env, check=True,
                             timeout=5, input="/inspect\n/quit\n", text=True, capture_output=True)
    assert "child result in audit only" in inspect.stdout
    for binary in [args[0], rust]:
        subprocess.run([binary, "--resume", journal, "-p", "again"], cwd=tmp, env=env, check=True, timeout=6)
        assert "child result in audit only" not in str(seen[-1])
    for prompt in ["loop", "overflow", "missing"]:
        subprocess.run([*args, "--yolo", "-p", prompt], cwd=tmp, env=env, check=True, timeout=5)
        assert "resource limit" in seen[-1]["messages"][-1]["content"]
    os.mkfifo(Path(tmp, "rendezvous"))
    subprocess.run([*args, "--yolo", "-p", "parallel"], cwd=tmp, env=env, check=True, timeout=5)
    assert seen[-1]["messages"][-1]["content"] == "parallel-ok", seen[-1]["messages"][-1]
    print("Bounded VM, child approvals, audit replay, concurrent shell children and isolation passed")
