"""Run the browser reviewer (web/index.html) on this computer, with the API key kept here.

    cwqc-web                 # http://127.0.0.1:8765, opens the browser
    cwqc-web --port 9000 --no-open

The page talks to this server, never to the key: POST /api/messages is passed on to the Claude
Messages API with ANTHROPIC_API_KEY (from the environment or a .env file, see cwqc.env).
The server listens on 127.0.0.1 only and refuses requests from other web pages (Origin check),
so a site you visit cannot spend the key through it.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import urllib.error
import urllib.request
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .env import load_env

WEB = Path(__file__).resolve().parents[2] / "web"
UPSTREAM = os.environ.get("CWQC_API_URL", "https://api.anthropic.com/v1/messages")
MAX_BODY = 60 * 1024 * 1024  # page images, base64


class Handler(SimpleHTTPRequestHandler):
    server_version = "cwqc-web"

    def log_message(self, fmt, *args):  # quiet: one line per API call only
        if self.path.startswith("/api/"):
            super().log_message(fmt, *args)

    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        return origin is None or origin in (f"http://{host}", f"https://{host}")

    def do_GET(self):
        if self.path.split("?")[0] == "/api/health":
            return self._json(200, {"ok": True, "key": bool(os.environ.get("ANTHROPIC_API_KEY"))})
        return super().do_GET()

    def do_POST(self):
        if self.path.split("?")[0] != "/api/messages":
            return self._json(404, {"error": {"message": "not found"}})
        if not self._same_origin():
            return self._json(403, {"error": {"message": "requests from other sites are refused"}})
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            return self._json(503, {"error": {"message": "ANTHROPIC_API_KEY is not set (add it to .env)"}})
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            return self._json(413, {"error": {"message": "request too large"}})
        body = self.rfile.read(n)
        try:
            json.loads(body)
        except ValueError:
            return self._json(400, {"error": {"message": "body is not JSON"}})
        req = urllib.request.Request(UPSTREAM, data=body, method="POST", headers={
            "content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"})
        try:
            up = urllib.request.urlopen(req, timeout=600)
        except urllib.error.HTTPError as e:
            up = e  # the API's own error: passed on as it is
        except (OSError, http.client.HTTPException) as e:  # refused, reset, timed out: the page tries again
            return self._json(502, {"error": {"message": f"could not reach the Claude API: {getattr(e, 'reason', e)}"}})
        with up:
            self._relay(up)

    def _relay(self, up) -> None:
        """Pass the reply on as it arrives (the page asks for a stream). If either side drops, close the
        connection: the page sees a reply without its end and tries again, or has gone away itself."""
        self.close_connection = True
        try:
            self.send_response(up.status)
            for h in ("Content-Type", "Content-Length", "Retry-After"):
                if up.headers.get(h):
                    self.send_header(h, up.headers[h])
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            while chunk := up.read1(65536):
                self.wfile.write(chunk)
                self.wfile.flush()
        except (OSError, http.client.HTTPException) as e:
            self.log_error("reply cut off: %s", e)


def make_server(port: int = 8765, web: Path = WEB) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(web)))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Serve the browser worksheet reviewer locally.")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true", help="do not open a browser")
    a = ap.parse_args(argv)
    env = load_env()
    if env is None and (WEB.parent / ".env").is_file():
        env = load_env(WEB.parent / ".env")
    if not (WEB / "ocr" / "tesseract.min.js").exists():
        print("Note: web/ocr is empty, so OCR loads from a CDN. Run scripts/fetch_web_ocr.sh to keep it local.")
    srv = make_server(a.port)
    url = f"http://127.0.0.1:{a.port}/"
    key = "found" if os.environ.get("ANTHROPIC_API_KEY") else "NOT set (the page will ask for one)"
    print(f"Worksheet reviewer at {url}  (API key {key}{f', from {env}' if env else ''})  Ctrl+C to stop.")
    if not a.no_open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
