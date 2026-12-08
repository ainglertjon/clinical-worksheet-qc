"""The local server for the browser page: health, origin check, and the key staying server-side."""
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from cwqc import web


@pytest.fixture
def servers(monkeypatch):
    seen = {}

    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            seen["key"] = self.headers.get("x-api-key")
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            out = json.dumps({"content": [{"type": "text", "text": "[]"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    monkeypatch.setattr(web, "UPSTREAM", f"http://127.0.0.1:{up.server_port}/")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    srv = web.make_server(0)
    for s in (up, srv):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", seen
    for s in (up, srv):
        s.shutdown()
        s.server_close()


def post(url, body, origin=None):
    h = {"content-type": "application/json"}
    if origin:
        h["Origin"] = origin
    req = urllib.request.Request(url + "/api/messages", data=json.dumps(body).encode(), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_health_and_page(servers):
    base, _ = servers
    with urllib.request.urlopen(base + "/api/health") as r:
        assert json.loads(r.read()) == {"ok": True, "key": True}
    with urllib.request.urlopen(base + "/") as r:
        assert b"Worksheet reviewer" in r.read()


def test_proxy_adds_key_and_refuses_other_sites(servers):
    base, seen = servers
    code, out = post(base, {"model": "m", "messages": []}, origin=base)
    assert code == 200 and out["content"][0]["text"] == "[]"
    assert seen["key"] == "sk-ant-test" and seen["body"]["model"] == "m"
    code, out = post(base, {"model": "m", "messages": []}, origin="https://evil.example")
    assert code == 403
