"""Exercise the actual HTTPS providers, OAuth and RPC with an isolated local TLS proxy.

No provider credentials, Codex executable, public DNS, or external network needed.
"""
import base64
import hashlib
import http.client
import http.server
import json
import os
from pathlib import Path
import pty
import select
import socket
import ssl
import subprocess
import tempfile
import termios
import threading
import time
from urllib.parse import parse_qs, urlparse, urlencode


from test_paths import assert_restored, terminal_state, habibi as binary
hosts = ["auth.openai.com", "api.openai.com", "platform.claude.com", "api.anthropic.com"]
requests = []
tokens = []
listings = []
revocations = []
scopes = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
issued = "oaiapp_habibi_fixture"
flow = {}
refresh_error = None
revoke_status = 200


def encoded(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


access = "opaque-private-access"


def id_token(client):
    now = int(time.time())
    claims = dict(iss="https://auth.openai.com", aud=client, sub="fixture-user",
                  email="fixture@example.org", iat=now, exp=now+3600, nonce=flow["nonce"])
    claims.update(flow.get("claims", {}))
    header = dict(alg="RS256", kid="fixture")
    data = ".".join(encoded(json.dumps(x).encode()) for x in (header, claims)).encode()
    signature = subprocess.check_output(["openssl", "dgst", "-sha256", "-sign", key], input=data)
    if flow.get("bad_signature"):
        signature = bytes([signature[0] ^ 1]) + signature[1:]
    return data.decode() + "." + encoded(signature)


class Proxy(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_CONNECT(self):
        assert self.path in [h + ":443" for h in hosts]
        self.send_response_only(200)
        self.end_headers()
        with tls.wrap_socket(self.connection, server_side=True) as stream:
            Fixture(stream, self.client_address, self.server)


class Fixture(Proxy):
    def reply(self, status, data=None):
        raw = b"" if data is None else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("x-request-id", "req_fixture")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/.well-known/jwks.json":
            assert self.headers["Host"] == hosts[0] and "Authorization" not in self.headers
            return self.reply(200, dict(keys=[jwk]))
        assert self.headers["Host"] == hosts[1] and self.path == "/v1/models"
        assert self.headers["Authorization"] == "Bearer " + access
        listings.append(self.path)
        self.reply(200, dict(models=[
            dict(slug="hidden", display_name="internal", visibility="hide"),
            dict(slug="z-plan", display_name="Plan default", visibility="list"),
            dict(slug="a-plan", display_name="Plan fast", visibility="list")]))

    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        codex = self.headers["Host"] in hosts[:2]
        if self.path == "/api/accounts/oauth/revoke":
            assert self.headers["Host"] == hosts[0]
            revocations.append(parse_qs(data.decode()))
            return self.reply(revoke_status)
        if self.path.endswith("/oauth/token"):
            body = ({k: v[0] for k, v in parse_qs(data.decode()).items()}
                    if codex else json.loads(data))
            tokens.append(body)
            response = dict(access_token=access, expires_in=3600, refresh_token="private-rotated")
            if codex:
                assert self.headers["Host"] == hosts[0] and self.path == "/api/accounts/oauth/token"
                assert self.headers["Content-Type"] == "application/x-www-form-urlencoded"
                assert body["resource"] == "https://api.openai.com/v1" and "client_secret" not in body
                assert body["client_id"] == flow["client"]
                response.update(token_type="Bearer", scope=flow.get("scope", scopes))
                if body["grant_type"] == "authorization_code":
                    assert body["redirect_uri"] == flow["redirect"]
                    if body["code"] == "expired":
                        return self.reply(400, dict(error="invalid_grant"))
                    response["id_token"] = id_token(body["client_id"])
                else:
                    assert body["grant_type"] == "refresh_token" and "scope" not in body
                    if refresh_error:
                        return self.reply(*refresh_error)
                    response["refresh_token"] = "private-next"
            return self.reply(200, response)
        assert self.headers["Authorization"] == "Bearer " + access
        body = json.loads(data)
        requests.append(body)
        if codex:
            assert self.headers["Host"] == hosts[1] and self.path == "/v1/responses"
            assert not any(h in self.headers for h in ("ChatGPT-Account-Id", "OpenAI-Beta", "session-id", "originator"))
            assert not body["store"] and body["stream"]
            assert body["tools"][0]["type"] == "namespace" and body["tools"][0]["name"] == "habibi"
            assert body["tools"][0]["tools"][0]["parameters"]["type"] == "object"
            rows = body["input"]
            tool = rows[-1].get("type") == "function_call_output"
            if body["model"] == "limit":
                return self.reply(429, dict(error=dict(code="subscription_sharing_usage_limit_exceeded", message=access)))
        else:
            assert self.path == "/v1/messages" and self.headers["anthropic-version"]
            assert body["tools"][0]["input_schema"]["type"] == "object"
            rows = body["messages"]
            tool = rows[-1]["content"][0]["type"] == "tool_result"
        if body["model"] == "retry" and len(requests) == 1:
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b"never display this error")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def event(kind, **kwargs):
            raw = json.dumps(dict(type=kind, **kwargs), ensure_ascii=False)
            data = f"event: {kind}\r\ndata: {raw}\r\n\r\n".encode()
            cut = data.find("界".encode()) + 1
            self.wfile.write(data[:cut])
            self.wfile.write(data[cut:])

        if body["model"] == "hold":
            event("response.output_text.delta", delta="held")
            self.connection.settimeout(4)
            self.connection.recv(1)
            return
        if body["model"] == "stream-limit":
            event("response.output_text.delta", delta="partial")
            event("response.failed", response=dict(error=dict(code="subscription_sharing_usage_limit_exceeded", message=access)))
            return
        use = not tool and rows[-1]["content"][0].get("text") == "read"
        if codex:
            if use:
                output = [dict(type="reasoning", encrypted_content="opaque"),
                          dict(type="function_call", namespace="habibi", name="read", call_id="call-123",
                               arguments=json.dumps({"path": "sample", "offset": 2}))]
            else:
                output = [dict(type="message", role="assistant",
                               content=[dict(type="output_text", text="hello 界")])]
                event("response.output_text.delta", delta="hello ")
                event("response.output_text.delta", delta="界")
            for i, block in enumerate(output):
                event("response.output_item.done", item=block, output_index=i)
            if body["model"] == "broken":
                return
            event("response.completed", response=dict(status="completed", output=output))
        else:
            def block(i, base, deltas):
                event("content_block_start", index=i, content_block=base)
                for delta in deltas:
                    event("content_block_delta", index=i, delta=delta)
                event("content_block_stop", index=i)
            if use:
                block(0, dict(type="thinking", thinking=""),
                      [dict(type="thinking_delta", thinking="opaque"),
                       dict(type="signature_delta", signature="signed")])
                block(1, dict(type="tool_use", id="call-123", name="read", input={}),
                      [dict(type="input_json_delta", partial_json=p)
                       for p in ['{"path":"sam', 'ple","offset":2}']])
            else:
                block(0, dict(type="text", text=""),
                      [dict(type="text_delta", text=t) for t in ("hello ", "界")])
            reason = "max_tokens" if body["model"] == "broken" else ("tool_use" if use else "end_turn")
            event("message_delta", delta=dict(stop_reason=reason))
            event("message_stop")


with tempfile.TemporaryDirectory() as tmp, http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy) as server:
    root = Path(tmp)
    cert = root / "ca.pem"
    key = root / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=fixture",
                    "-addext", "subjectAltName=" + ",".join("DNS:" + h for h in hosts)],
                   check=True, stderr=subprocess.PIPE)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    n = subprocess.check_output(["openssl", "rsa", "-in", key, "-noout", "-modulus"], text=True)
    jwk = dict(kty="RSA", alg="RS256", use="sig", kid="fixture",
               n=encoded(bytes.fromhex(n.strip().split("=")[1])), e="AQAB")
    tls.load_cert_chain(cert, key)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = dict(HOME=tmp, PATH="/nonexistent", SSL_CERT_FILE=str(cert), HABIBI_NO_BROWSER="1",
               HTTPS_PROXY=f"http://127.0.0.1:{server.server_port}")
    (root / "sample").write_text("first\nsecond\n")

    def run(*args, ok=True, cwd=root):
        p = subprocess.run([binary, *args], input="", text=True, cwd=cwd, env=env,
                           capture_output=True, timeout=10)
        assert (p.returncode == 0) == ok, (args, p.stdout, p.stderr)
        assert all(s not in p.stdout + p.stderr for s in [access, "private-rotated", "opaque"])
        return p.stdout

    assert "claude-sonnet" in run("models")
    plan_file = root / ".config/habibi-blood/auth/chatgpt.json"
    legacy = root / ".config/habibi/auth/codex.json"
    legacy.parent.mkdir(parents=True, mode=0o700)
    legacy.write_text("preserve the Rust login")
    legacy.chmod(0o600)
    run("models", "chatgpt", ok=False)
    assert not listings
    host_id = None

    def login(*args, client=issued, new=False, hint=False, ok=True, callback=None, retry=False, **override):
        global host_id
        p = subprocess.Popen([binary, "login", *args], cwd=tmp, env=env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        flow.clear()
        flow.update(client=client, **override)
        try:
            for attempt in range(1 + int(retry)):
                assert "Continue with ChatGPT" in p.stdout.readline()
                link = p.stdout.readline().strip()
                assert "id_token_hint" not in link
                assert "Waiting" in p.stdout.readline()
                if hint:
                    local = urlparse(link)
                    assert local.hostname == "127.0.0.1" and local.path.startswith("/start/")
                    conn = http.client.HTTPConnection(local.hostname, local.port, timeout=4)
                    conn.request("GET", local.path)
                    redirect = conn.getresponse()
                    assert redirect.status == 302
                    link = redirect.headers["Location"]
                    conn.close()
                url = urlparse(link)
                assert (url.scheme, url.netloc, url.path) == ("https", hosts[0], "/api/accounts/authorize")
                params = {k: v[0] for k, v in parse_qs(url.query).items()}
                first = new and attempt == 0
                assert params["client_id"] == ("dynamic_agent_client" if first else client)
                assert params.get("agent_name_hint") == ("Habibi Blood" if first else None)
                assert ("id_token_hint" in params) == hint
                assert ("prompt" in params) == ("--consent" in args)
                assert params.get("prompt", "consent") == "consent"
                assert params["resource"] == "https://api.openai.com/v1"
                assert params["scope"].split() == scopes.split()
                assert params["response_type"] == "code" and params["code_challenge_method"] == "S256"
                assert len({params["nonce"], params["state"], params["code_challenge"]}) == 3
                assert params["nonce"] != flow.get("nonce")
                store = json.loads(plan_file.read_text())
                host_id = host_id or store["ext_agent_host_id"]
                assert host_id.startswith("urn:uuid:") and params["ext_agent_host_id"] == host_id
                flow.update(nonce=params["nonce"], redirect=params["redirect_uri"])
                redirect = urlparse(flow["redirect"])
                assert redirect.hostname == "127.0.0.1" and redirect.path == "/auth/callback"
                fields = dict(code="expired" if retry and first else "fixture")
                if first:
                    fields["client_id"] = client
                if callback is not None:
                    fields = callback
                before = len(tokens)
                for state in ("wrong", params["state"]):
                    conn = http.client.HTTPConnection(redirect.hostname, redirect.port, timeout=4)
                    conn.request("GET", redirect.path + "?" + urlencode(dict(fields, state=state)))
                    assert conn.getresponse().status == (400 if state == "wrong" or callback is not None else 200)
                    conn.close()
            out, err = p.communicate(timeout=6)
            assert (p.returncode == 0) == ok, (out, err)
            assert all(s not in out + err for s in [access, "private-rotated", "id_token_hint", "eyJ"])
            if callback is not None:
                assert len(tokens) == before
            else:
                assert encoded(hashlib.sha256(tokens[-1]["code_verifier"].encode()).digest()) == params["code_challenge"]
            return out + err
        finally:
            p.kill()
            p.wait()

    def terminal_until(master, token, output=b""):
        end = time.monotonic() + 4
        while token not in output:
            assert time.monotonic() < end and select.select([master], [], [], 3)[0]
            output += os.read(master, 65536)
        assert all(s not in output for s in (access.encode(), b"private-rotated", b"eyJ", b"pasted-code"))
        return output

    def private_callback():
        master, slave = pty.openpty()
        initial = terminal_state(slave)
        p = subprocess.Popen([binary, "login", "chatgpt"], cwd=tmp, env=env, stdin=slave, stdout=slave, stderr=slave)
        try:
            output = terminal_until(master, b"Esc cancels.")
            link = next(line for line in output.decode().splitlines() if line.startswith("https://"))
            params = parse_qs(urlparse(link).query)
            flow.clear()
            flow.update(client=issued, nonce=params["nonce"][0], redirect=params["redirect_uri"][0])
            callback = flow["redirect"] + "?" + urlencode(dict(code="pasted-code", client_id=issued, state=params["state"][0]))
            assert not termios.tcgetattr(slave)[3] & termios.ECHO
            os.write(master, callback.encode() + b"\r")
            terminal_until(master, b"ChatGPT plan enabled")
            assert p.wait(3) == 0
            assert_restored(slave, initial)
            assert tokens[-1]["code"] == "pasted-code"
        finally:
            p.kill()
            p.wait()
            os.close(master)
            os.close(slave)

    def model_picker():
        master, slave = pty.openpty()
        termios.tcsetwinsize(slave, (25, 118))
        p = subprocess.Popen([binary, "--provider", "chatgpt", "--ephemeral", "--no-mcp"],
                             cwd=tmp, env=dict(env, TERM="xterm-256color"), stdin=slave, stdout=slave, stderr=slave)
        try:
            terminal_until(master, b"ChatGPT plan / z-plan")
            os.write(master, b"/model\r")
            terminal_until(master, b"Plan default (z-plan)")
            os.write(master, b"\x0e")
            terminal_until(master, b"Plan fast (a-plan)")
            os.write(master, b"\r")
            terminal_until(master, b"ChatGPT plan / a-plan")
            os.write(master, b"test\r")
            output = terminal_until(master, b"hello ")
            # The idle frame can redraw the same reply, and the PTY can
            # split the ready escape anywhere between two reads.
            terminal_until(master, b"\x1b[?2004h", output.partition(b"hello ")[2])
            assert requests[-1]["model"] == "a-plan"
            os.write(master, b"/quit\r")
            terminal_until(master, b"\x1b[?1049l")
            assert p.wait(3) == 0
        finally:
            p.kill()
            p.wait()
            os.close(master)
            os.close(slave)

    login("chatgpt", new=True, ok=False, callback=dict(code="missing-client"))
    login("chatgpt", new=True, ok=False, callback=dict(error="access_denied"))
    login("chatgpt", new=True, ok=False, bad_signature=True)
    login("chatgpt", new=True, ok=False, claims=dict(nonce="mismatched"))
    assert not json.loads(plan_file.read_text())["profiles"]
    assert "disabled" in login("chatgpt", new=True, scope="openid email profile offline_access")
    run("--provider", "openai", "--model", "z-plan", "--ephemeral", "-p", "test", ok=False)
    assert not requests and not listings
    assert "enabled" in login("openai", "--consent", hint=True)
    orig = plan_file.read_bytes()
    login("chatgpt", hint=True, ok=False, callback=dict(code="fixture", client_id="wrong"))
    login("chatgpt", hint=True, ok=False, claims=dict(sub="other-user"))
    assert plan_file.read_bytes() == orig
    assert run("models", "chatgpt") == "ChatGPT plan:\n  Plan default (z-plan)\n  Plan fast (a-plan)\n"
    assert "Plan default" in run("models", "codex")
    model_picker()
    assert "enabled" in login("chatgpt", "work", client="oaiapp_work", new=True, retry=True)
    assert "* work" in run("accounts", "chatgpt")
    login("codex", "default", hint=True)
    assert "* default" in run("accounts", "chatgpt")
    print("Dynamic registration, host reuse, signed identity, account isolation and consent passed")
    for name in ("codex", "claude"):
        auth = plan_file if name == "codex" else root / ".config/habibi/auth/claude.json"
        if name == "claude":
            p = subprocess.Popen([binary, "login", name], cwd=tmp, env=env, text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
            try:
                assert "Open" in p.stdout.readline()
                params = parse_qs(urlparse(p.stdout.readline().strip()).query)
                redirect = urlparse(params["redirect_uri"][0])
                for state, status in [("wrong", 400), (params["state"][0], 200)]:
                    conn = http.client.HTTPConnection("127.0.0.1", redirect.port, timeout=4)
                    conn.request("GET", redirect.path + "?code=fixture&state=" + state)
                    assert conn.getresponse().status == status
                    conn.close()
                assert p.wait(5) == 0, p.stderr.read()
            finally:
                p.kill()
                p.wait()
            verifier = tokens[-1]["code_verifier"]
            assert encoded(hashlib.sha256(verifier.encode()).digest()) == params["code_challenge"][0]
        assert tokens[-1]["code"] == "fixture" and tokens[-1]["grant_type"] == "authorization_code"
        assert auth.stat().st_mode & 0o777 == 0o600 and auth.parent.stat().st_mode & 0o777 == 0o700
        stored = json.loads(auth.read_text())
        record = stored["profiles"][0] if name == "codex" else stored
        record["expires_at"] = int(time.time())
        auth.write_text(json.dumps(stored))
        args = ["--provider", "chatgpt" if name == "codex" else name]
        log = root / f"{name}.jsonl"
        requests.clear()
        assert run(*args, "--session", log, "--yolo", "-p", "read") == "hello 界\n"
        assert tokens[-1]["grant_type"] == "refresh_token" and tokens[-1]["refresh_token"] == "private-rotated"
        assert len(requests) == 2 and "opaque" in str(requests[-1])
        if name == "codex":
            assert requests[0]["model"] == "z-plan"
        assert "second" in str(requests[-1]) and "first" not in str(requests[-1])
        assert access not in log.read_text() and "private-rotated" not in log.read_text()
        entries = [json.loads(line) for line in log.read_text().splitlines()]
        assert entries[0]["config"]["provider"] == name
        assert entries[3]["message"]["tool_calls"][0]["id"] == entries[4]["message"]["call_id"] == "call-123"
        run("--resume", log, "-p", "again", cwd=root.parent)
        assert "second" in str(requests[-1]) and "again" in str(requests[-1])
        requests.clear()
        run(*args, "--ephemeral", "--model", "broken", "--yolo", "-p", "read", ok=False)
        assert len(requests) == 1
        run(*args, "--ephemeral", "-p", "read")
        assert "Denied by user" in str(requests[-1])
        if name == "codex":
            assert json.loads(auth.read_text())["profiles"][0]["refresh_token"] == "private-next"
            for model in ["limit", "stream-limit"]:
                requests.clear()
                limited = subprocess.run([binary, *args, "--ephemeral", "--model", model, "-p", "test"],
                                         cwd=root, env=env, capture_output=True, text=True, timeout=5)
                diagnostic = limited.stdout + limited.stderr
                assert limited.returncode and "https://chatgpt.com/settings/usage" in diagnostic
                assert access not in diagnostic and len(requests) == 1
                if model == "limit":
                    assert "req_fixture" in diagnostic
            requests.clear()
            assert run(*args, "--ephemeral", "--model", "retry", "-p", "test") == "hello 界\n"
            assert len(requests) == 2
            p = subprocess.Popen([binary, *args, "--model", "hold", "--rpc", "-p", "test"],
                                 cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            try:
                ready = json.loads(p.stdout.readline())
                assert json.loads(p.stdout.readline())["event"] == "run_started"
                assert json.loads(p.stdout.readline())["text"] == "held"
                with socket.socket(socket.AF_UNIX) as sock:
                    sock.settimeout(3)
                    sock.connect(ready["socket"])
                    sock.sendall(b'{"id":1,"method":"stop"}\n')
                    assert json.loads(sock.recv(1024))["result"]["accepted"]
                assert json.loads(p.stdout.readline())["cancelled"]
                assert json.loads(p.stdout.readline())["cancelled"]
                assert "held" not in Path(ready["journal"]).read_text()
                p.stdin.close()
                assert p.wait(3) == 0
            finally:
                p.kill()
                p.wait()
        auth.chmod(0o644)
        run(*args, "--ephemeral", "-p", "no", ok=False)
        auth.chmod(0o600)
        run("logout", name)
        if name == "codex":
            assert revocations[-1] == dict(token=["private-next"], token_type_hint=["refresh_token"], client_id=[issued])
            signed_out = json.loads(auth.read_text())["profiles"][0]
            assert not any(signed_out[k] for k in ("access_token", "refresh_token", "id_token"))
            assert signed_out["client_id"] == issued
            assert legacy.read_text() == "preserve the Rust login"
            private_callback()
            stored = json.loads(auth.read_text())
            stored["profiles"][0]["expires_at"] = 0
            auth.write_text(json.dumps(stored))
            refresh_error = (503, {"error": "temporarily_unavailable"})
            run("models", "chatgpt", ok=False)
            assert json.loads(auth.read_text()) == stored
            refresh_error = (400, {"error": "invalid_grant"})
            run("models", "chatgpt", ok=False)
            assert not json.loads(auth.read_text())["profiles"][0]["refresh_token"]
            revoke_status = 503
            unconfirmed = subprocess.run([binary, "logout", "chatgpt", "work"], cwd=root, env=env,
                                          text=True, capture_output=True, timeout=6, check=True)
            assert "not confirmed" in unconfirmed.stderr and len(revocations) == 4
            assert "private-rotated" not in auth.read_text()
        else:
            assert not auth.exists()
        print("ChatGPT plan" if name == "codex" else name, "native HTTPS, PKCE, refresh, tools, stream validation, journal replay and logout passed")
