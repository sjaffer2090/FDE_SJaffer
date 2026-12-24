"""Serve the demo page. Standard library only, so the page adds no dependency.

There is no login, so it is for one person on their own computer. Three things keep other web
sites out: it listens on this computer only, it answers only to a local host name (which stops
DNS rebinding), and it accepts only JSON (which a foreign page can't send without permission).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from typing import Any

from pydantic import ValidationError

from ..observability import configure
from .demo import ACTIONS, Demo

PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
LOCAL_NAMES = {"localhost", "127.0.0.1", "[::1]"}
MAX_BODY = 100_000


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows this option would let two servers share one port without an error.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address: tuple[str, int], demo: Demo) -> None:
        self.demo = demo
        self.lock = threading.Lock()
        folder = files("coldchain_agent.web").joinpath("static")
        self.pages = {
            path: (folder.joinpath(name).read_bytes(), kind) for path, (name, kind) in PAGES.items()
        }
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server: Server
    timeout = 30

    def log_message(self, format: str, *args: Any) -> None:
        """Stay quiet. Request lines are noise here, and errors are printed below."""

    def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, value: Any) -> None:
        self._send(status, json.dumps(value, default=str).encode())

    def _is_local(self) -> bool:
        host = self.headers.get("Host", "").lower()
        name = host if host.endswith("]") else host.rpartition(":")[0] or host
        if name in LOCAL_NAMES:
            return True
        self._json(403, {"error": "Open this page through http://localhost."})
        return False

    def do_GET(self) -> None:
        if not self._is_local():
            return
        path = self.path.partition("?")[0]
        if path == "/ping":
            self._json(200, {"status": "ok"})
        elif path in self.server.pages:
            self._send(200, *self.server.pages[path])
        else:
            self._json(404, {"error": "Not found."})

    def do_POST(self) -> None:
        if not self._is_local():
            return
        name = self.path.removeprefix("/api/")
        length = self.headers.get("Content-Length", "")
        if self.headers.get_content_type() != "application/json":
            self._json(415, {"error": "Send JSON."})
        elif not length.isdecimal() or int(length) > MAX_BODY:
            self._json(413, {"error": "The request is too large."})
        elif name not in ACTIONS or not self.path.startswith("/api/"):
            self._json(404, {"error": "Not found."})
        else:
            self._json(*self._run(name, self.rfile.read(int(length))))

    def _run(self, name: str, body: bytes) -> tuple[int, Any]:
        try:
            arguments = json.loads(body)
            if not isinstance(arguments, dict):
                raise ValueError("Send a JSON object.")
            with self.server.lock:
                return 200, self.server.demo.run(name, arguments)
        except ValidationError as error:
            first = error.errors()[0]
            field = ".".join(str(part) for part in first["loc"])
            return 400, {"error": f"{field}: {first['msg']}"}
        except ValueError as error:
            return 400, {"error": str(error)}
        except Exception:
            traceback.print_exc()
            return 500, {"error": "Something broke. The terminal shows the details."}


def serve(host: str, port: int) -> None:
    demo = Demo(configure(keep_in_memory=True))
    try:
        server = Server((host, port), demo)
    except OSError as error:
        sys.exit(f"Can't use port {port} ({error.strerror}). Try: coldchain web --port 8001")
    print(f"Open http://localhost:{port} in a browser. Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        server.server_close()
