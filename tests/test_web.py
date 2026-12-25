"""The local server for the browser page: health, origin check, and the key staying server-side."""
import http.client
import json
import socket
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


def raw_upstream(monkeypatch, handle):
    """An API stand-in that answers each connection with `handle(handler)`; returns the page server's URL and both."""
    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            handle(self)

    up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    monkeypatch.setattr(web, "UPSTREAM", f"http://127.0.0.1:{up.server_port}/")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    srv = web.make_server(0)
    for s in (up, srv):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_port}", (up, srv)


def stop(pair):
    for s in pair:
        s.shutdown()
        s.server_close()


def test_a_dropped_connection_is_reported_not_a_crash(monkeypatch):
    base, pair = raw_upstream(monkeypatch, lambda h: h.connection.shutdown(socket.SHUT_RDWR))
    try:
        code, out = post(base, {"model": "m"})
        assert code == 502 and "could not reach the Claude API" in out["error"]["message"]
    finally:
        stop(pair)


def test_api_errors_are_passed_on_with_retry_after(monkeypatch):
    def busy(h):
        out = b'{"error": {"type": "rate_limit_error", "message": "slow down"}}'
        h.send_response(429)
        h.send_header("Retry-After", "7")
        h.send_header("Content-Length", str(len(out)))
        h.end_headers()
        h.wfile.write(out)

    base, pair = raw_upstream(monkeypatch, busy)
    try:
        req = urllib.request.Request(base + "/api/messages", data=b"{}", method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 429 and e.value.headers["Retry-After"] == "7"
        assert json.loads(e.value.read())["error"]["type"] == "rate_limit_error"
    finally:
        stop(pair)


def test_a_streamed_reply_is_passed_on_as_it_arrives(monkeypatch):
    seen_first = threading.Event()

    def stream(h):
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.end_headers()
        h.wfile.write(b"data: one\n\n")
        h.wfile.flush()
        seen_first.wait(5)          # the rest is sent only once the page side has the first part
        h.wfile.write(b"data: two\n\n")

    base, pair = raw_upstream(monkeypatch, stream)
    try:
        req = urllib.request.Request(base + "/api/messages", data=b"{}", method="POST")
        with urllib.request.urlopen(req, timeout=4) as r:
            assert r.headers["Content-Type"] == "text/event-stream"
            assert r.read1(100) == b"data: one\n\n"
            seen_first.set()
            assert r.read() == b"data: two\n\n"
    finally:
        seen_first.set()
        stop(pair)


def test_a_reply_cut_off_midway_does_not_look_complete(monkeypatch):
    def cut(h):
        h.send_response(200)
        h.send_header("Content-Length", "1000")
        h.end_headers()
        h.wfile.write(b"data: one\n\n")

    base, pair = raw_upstream(monkeypatch, cut)
    try:
        req = urllib.request.Request(base + "/api/messages", data=b"{}", method="POST")
        with pytest.raises(http.client.IncompleteRead), urllib.request.urlopen(req, timeout=4) as r:
            r.read()
    finally:
        stop(pair)
