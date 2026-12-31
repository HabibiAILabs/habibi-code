"""Local MCP protocol fixture; invoked only by Rust tests. No third-party packages."""
import os
from pathlib import Path
import json
import queue
import select
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

transport, mode = sys.argv[1:3]
lock = threading.RLock()
output_lock = threading.Lock()
subscriptions = {}
marker = Path(sys.argv[3]) if len(sys.argv) > 3 else None
generation = int(marker.read_text()) + 1 if marker and marker.exists() else 1
if marker:
    marker.write_text(str(generation))
state = 1 if generation > 1 else 0
lists = 0
version = "2026-07-28"
subkey = "io.modelcontextprotocol/subscriptionId"


def stdio_send(value):
    with output_lock:
        print(json.dumps(value), flush=True)


def notify(method, extra=None):
    with lock:
        for sid, (send, filt) in list(subscriptions.items()):
            field = {"notifications/tools/list_changed": "toolsListChanged",
                     "notifications/prompts/list_changed": "promptsListChanged",
                     "notifications/resources/list_changed": "resourcesListChanged",
                     "notifications/resources/updated": "resourceSubscriptions"}.get(method)
            if field and not filt.get(field):
                continue
            params = dict(extra or {})
            if mode != "legacy":
                params["_meta"] = {subkey: sid}
            send({"jsonrpc": "2.0", "method": method, "params": params})


def change(n):
    global state
    with lock:
        state = n
    notify("notifications/tools/list_changed")


def handle(msg, send):
    global lists, state
    method = msg["method"]
    rid = msg.get("id")
    params = msg.get("params", {})

    def result(data):
        send({"jsonrpc": "2.0", "id": rid, "result": data})

    def error(code=-32601):
        send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": "fixture rejection"}})

    if method == "server/discover":
        if mode == "legacy":
            error()
        else:
            assert params["_meta"]["io.modelcontextprotocol/protocolVersion"] == version
            result({"resultType": "complete", "supportedVersions": [version],
                    "capabilities": ({"resources": {"subscribe": True}} if mode == "resources" else {"tools": {"listChanged": True}, "resources": {"subscribe": True}}),
                    "ttlMs": 0, "cacheScope": "private"})
        return
    if mode != "legacy" and rid is not None:
        assert params["_meta"]["io.modelcontextprotocol/protocolVersion"] == version, msg
        assert params["_meta"]["io.modelcontextprotocol/clientInfo"]["name"] == "habibi", msg
    if method == "initialize":
        assert mode == "legacy"
        assert params["protocolVersion"] == "2025-11-25"
        result({"protocolVersion": "2025-11-25", "capabilities": {"tools": {"listChanged": True}},
                "serverInfo": {"name": "fixture", "version": "1"}})
        subscriptions[0] = (send, {"toolsListChanged": True})
    elif method == "notifications/initialized":
        pass
    elif method == "subscriptions/listen":
        if marker:
            listens = marker.with_suffix(".listens")
            listens.write_text(str(int(listens.read_text()) + 1 if listens.exists() else 1))
        if mode == "unsupported":
            error()
            return
        filt = params["notifications"]
        ack = {} if mode == "partial" else filt
        if mode == "badack":
            ack = {"promptsListChanged": True}
        if mode == "beforeack":
            send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed", "params": {"_meta": {subkey: rid}}})
            return
        send({"jsonrpc": "2.0", "method": "notifications/subscriptions/acknowledged",
              "params": {"notifications": ack, "_meta": {subkey: rid}}})
        with lock:
            subscriptions[rid] = (send, ack)
    elif method == "notifications/cancelled":
        with lock:
            subscriptions.pop(params.get("requestId"), None)
        if marker:
            marker.with_suffix(".closed").write_text("cancelled")
    elif method == "tools/list":
        assert mode != "resources", "resource-only servers must not receive tools/list"
        with lock:
            lists += 1
            n = state
        tools = [{"name": "control", "description": "fixture control", "inputSchema": {"type": "object"}}]
        if mode == "empty" and n == 0:
            tools = []
            threading.Timer(0.1, change, args=(1,)).start()
        elif n == 0:
            tools.append({"name": "old", "inputSchema": {"type": "object"}})
        elif n == 1:
            tools.append({"name": "new", "inputSchema": {"type": "object", "properties": {"value": {"type": "integer"}}}})
        elif n == 2:
            tools.append({"name": "new", "description": "changed schema", "inputSchema": {"type": "object", "properties": {"value": {"type": "string"}}}})
        elif n == 4:
            tools.append({"name": "bad", "inputSchema": {"type": "string"}})
        elif n == 5:
            tools.append(tools[0])
        elif n == 6:
            result({"tools": tools, "nextCursor": "repeat"})
            return
        result({"tools": tools})
    elif method == "tools/call":
        args = params.get("arguments", {})
        command = args.get("command", "change")
        if command == "drop":
            state = 1
            result({"content": [], "isError": False})
            if transport == "stdio":
                os._exit(0)
            with lock:
                for emit, _ in list(subscriptions.values()):
                    emit(None)
            return
        if command == "progress":
            send({"jsonrpc":"2.0", "method":"notifications/progress", "params":{"progressToken":params["_meta"]["progressToken"], "progress":1, "total":2}})
            send({"jsonrpc":"2.0", "method":"notifications/message", "params":{"level":"info", "data":"fixture log"}})
        if command == "change":
            change(args.get("state", 1))
        elif command == "events":
            notify("notifications/prompts/list_changed")
            notify("notifications/resources/list_changed")
            notify("notifications/resources/updated", {"uri": "file:///fixture"})
        elif command == "storm":
            for _ in range(1000):
                change(1)
                # Overflow the unread host bus, not the SDK's transport queue.
                time.sleep(0.002)
        elif command in ("close", "wrong", "unrequested"):
            with lock:
                for sid, (emit, _) in list(subscriptions.items()):
                    if command == "close":
                        emit({"jsonrpc": "2.0", "id": sid, "result": {"resultType": "complete", "_meta": {subkey: sid}}})
                        subscriptions.pop(sid)
                    else:
                        emit({"jsonrpc": "2.0", "method": "notifications/resources/updated",
                              "params": {"uri": "file:///other", "_meta": {subkey: sid if command == "unrequested" else "wrong-id"}}})
        result({"content": [{"type": "text", "text": str(lists)}], "isError": False})
    elif method in ("resources/subscribe", "resources/unsubscribe"):
        result({})
    else:
        error()


if transport == "stdio":
    for line in sys.stdin:
        handle(json.loads(line), stdio_send)
else:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_error(405)

        def do_POST(self):
            msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if msg["method"] == "subscriptions/listen" and mode != "unsupported":
                events = queue.Queue()
                handle(msg, events.put)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    while True:
                        try:
                            value = events.get(timeout=0.05)
                        except queue.Empty:
                            if select.select([self.connection], [], [], 0)[0] and not self.connection.recv(1):
                                break
                            continue
                        if value is None:
                            break
                        self.wfile.write(("event: message\ndata: " + json.dumps(value) + "\n\n").encode())
                        self.wfile.flush()
                        if "result" in value:
                            break
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with lock:
                        subscriptions.pop(msg["id"], None)
                    if marker:
                        marker.with_suffix(".closed").write_text("closed")
                self.close_connection = True
            else:
                results = []
                handle(msg, results.append)
                if len(results) > 1:
                    body = "".join("event: message\ndata: " + json.dumps(value) + "\n\n" for value in results).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = json.dumps(results[0]).encode() if results else b""
                self.send_response(200 if body else 202)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    print(server.server_address[1], flush=True)
    server.serve_forever()
