"""An isolated resource, authorization server, and model, all on loopback."""
import base64
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import select
import subprocess
import tempfile
import threading
from urllib.parse import urlparse, parse_qs
from urllib.request import urlopen

exe = Path(__file__).resolve().parent / "habibi-blood"
tokens, requests = [], []


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        if self.path == "/.well-known/oauth-protected-resource/mcp":
            self.reply(dict(resource=resource, authorization_servers=[base]))
        elif self.path == "/.well-known/oauth-authorization-server":
            self.reply(dict(issuer=base, code_challenge_methods_supported=["S256"],
                            registration_endpoint=base + "/register", token_endpoint=base + "/token",
                            authorization_endpoint=base + "/authorize"))
        else:
            self.send_error(404)

    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/register":
            assert json.loads(data)["token_endpoint_auth_method"] == "none"
            self.reply({"client_id": "registered"}, 201)
        elif self.path == "/token":
            body = parse_qs(data.decode())
            tokens.append(body)
            assert body["resource"] == [resource] and body["client_id"] == ["registered"]
            if "code" in body:
                assert body["code"] == ["login"]
                h = sha256(body["code_verifier"][0].encode()).digest()
                assert base64.urlsafe_b64encode(h).decode().rstrip("=") == challenge
                self.reply(dict(access_token="fixture-old", refresh_token="fixture-refresh", expires_in=1, token_type="Bearer"))
            else:
                assert body["refresh_token"] == ["fixture-refresh"]
                self.reply(dict(access_token="fixture-new", expires_in=3600, token_type="bearer"))
        elif self.path == "/api/chat":
            assert b"fixture-" not in data and not self.headers.get("Authorization")
            self.reply(dict(message=dict(role="assistant", content="ok"), done=True))
        else:
            req = json.loads(data)
            requests.append((self.path, self.headers.get("Authorization")))
            assert req["method"] == "server/discover"
            self.reply(dict(jsonrpc="2.0", id=req["id"], result=dict(
                resultType="complete", supportedVersions=["2026-07-28"], capabilities={})))


with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    resource = base + "/mcp"
    config = Path(tmp, ".config/habibi/mcp.json")
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps(dict(mcpServers={"main": dict(url=resource), "other": dict(url=base + "/other")},
                                      subscriptions={"main": {}, "other": {}})))
    env = dict(HOME=tmp, PATH="/usr/bin:/bin")
    p = subprocess.Popen([exe, "mcp", "login", "main", "--scope", "read"], cwd=tmp, env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
    try:
        assert select.select([p.stdout], [], [], 4)[0]
        assert "Open" in p.stdout.readline()
        query = parse_qs(urlparse(p.stdout.readline()).query)
        assert query["scope"] == ["read"] and query["resource"] == [resource]
        challenge = query["code_challenge"][0]
        with urlopen(query["redirect_uri"][0] + "?code=login&state=" + query["state"][0], timeout=5) as reply:
            assert reply.status == 200
        assert p.wait(3) == 0
    finally:
        p.kill()
        p.wait()
    auth = Path(tmp, ".config/habibi-blood/mcp-auth", sha256(resource.encode()).hexdigest() + ".json")
    assert not auth.stat().st_mode & 0o077

    def run(*args):
        result = subprocess.run([exe, *args], env=env, cwd=tmp, text=True, capture_output=True, timeout=5)
        assert not result.returncode and "fixture-" not in result.stdout + result.stderr, result

    run("--ollama-url", base, "-p", "hello")
    assert len(tokens) == 2 and requests == [("/mcp", "Bearer fixture-new"), ("/other", None)]
    assert json.loads(auth.read_text())["refresh"] == "fixture-refresh"
    run("mcp", "logout", "main")
    assert not auth.exists()
    run("--ollama-url", base, "-p", "hello")
    assert all(token is None for path, token in requests[2:])
    print("MCP OAuth registration, PKCE, refresh, endpoint isolation and logout passed")
