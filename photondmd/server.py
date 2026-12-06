"""HTTP API and debug web UI. Python stdlib plus numpy; Pillow only to accept
image files (raw frames need nothing).

GET  /                 debug web UI
GET  /api/health       {"ok": true}
GET  /api/status       size, fps, controller, light and frame state
GET  /api/frame.png    the frame on the DMD now (?max=640 decimates for a preview)
PUT  /api/frame        a frame: raw 8-bit grey, width*height bytes, row-major,
                       optionally zlib ("Content-Encoding: deflate"); or an image
                       file (Content-Type image/*, centred 1:1). ?source=label
POST /api/pattern      {"kind": "grating", "period": 12, "angle": 0, ...}
POST /api/light        {"on": true, "pwm": 200}   either key optional
POST /api/expose       {"ms": 500, "dark_frames": 2}   frame-exact, returns at once
POST /api/reinit       power-cycle the DLPC1438 (light off)
GET  /api/log          recent log lines

Every frame call returns after the frame is in the framebuffer and the next
vertical blank has passed: the DMD shows it from the following video frame on.
"""
import collections
import io
import json
import logging
import os
import socket
import struct
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import numpy as np

from .device import make_pattern

log = logging.getLogger("photondmd.server")
WEB_UI = os.path.join(os.path.dirname(__file__), "web", "index.html")
MAX_BODY = 16 << 20
LOG_LINES = collections.deque(maxlen=400)


class LogBuffer(logging.Handler):
    def emit(self, record):
        LOG_LINES.append(self.format(record))


def png_grey(a: np.ndarray) -> bytes:
    """8-bit greyscale PNG, stdlib only."""
    h, w = a.shape
    raw = np.concatenate([np.zeros((h, 1), np.uint8), a], axis=1).tobytes()  # filter 0 per row

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b""))


def fit_center(img: np.ndarray, w: int, h: int) -> np.ndarray:
    """Pad or crop to w x h around the centre, 1:1 pixels."""
    out = np.zeros((h, w), np.uint8)
    ih, iw = img.shape
    sy, sx, dy, dx = max(0, (ih - h) // 2), max(0, (iw - w) // 2), max(0, (h - ih) // 2), max(0, (w - iw) // 2)
    ch, cw = min(h, ih), min(w, iw)
    out[dy:dy + ch, dx:dx + cw] = img[sy:sy + ch, sx:sx + cw]
    return out


def decode_frame(body: bytes, content_type: str, encoding: str, size) -> np.ndarray:
    w, h = size
    if encoding == "deflate":
        body = zlib.decompress(body)
    if content_type.startswith("image/"):
        from PIL import Image  # python3-pil
        return fit_center(np.asarray(Image.open(io.BytesIO(body)).convert("L")), w, h)
    if len(body) != w * h:
        raise ValueError(f"a raw frame is {w}x{h} = {w * h} bytes, got {len(body)}")
    return np.frombuffer(body, np.uint8).reshape(h, w)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keep-alive: no TCP handshake per frame
    dmd = None

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._route("PUT")

    def _send(self, code, body, ctype="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _route(self, method):
        url = urlsplit(self.path)
        path, query = url.path.rstrip("/") or "/", parse_qs(url.query)
        body = b""
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                self.close_connection = True
                return self._send(413, {"error": f"body larger than {MAX_BODY} bytes"})
            body = self.rfile.read(length) if length else b""
            self._dispatch(method, path, query, body)
        except (ValueError, TypeError, KeyError, zlib.error) as e:
            self._send(400, {"error": f"{type(e).__name__}: {e}"})
        except Exception as e:
            log.exception("%s %s", method, path)
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def _dispatch(self, method, path, query, body):
        dmd = self.dmd
        arg = lambda k, d: query.get(k, [d])[0]  # noqa: E731
        js = lambda: json.loads(body) if body else {}  # noqa: E731
        if method == "GET" and path in ("/", "/index.html"):
            with open(WEB_UI, "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if method == "GET" and path == "/api/health":
            return self._send(200, {"ok": True})
        if method == "GET" and path == "/api/status":
            return self._send(200, dmd.status())
        if method == "GET" and path == "/api/frame.png":
            frame, m = dmd.current, int(arg("max", 0))
            if m and max(frame.shape) > m:
                k = -(-max(frame.shape) // m)
                frame = np.ascontiguousarray(frame[::k, ::k])
            return self._send(200, png_grey(frame), "image/png")
        if method in ("PUT", "POST") and path == "/api/frame":
            frame = decode_frame(body, self.headers.get("Content-Type", ""),
                                 self.headers.get("Content-Encoding", ""), dmd.size)
            return self._send(200, dmd.show(frame, source=arg("source", "frame")))
        if method == "POST" and path == "/api/pattern":
            params = js()
            kind = params.pop("kind", "blank")
            return self._send(200, dmd.show(make_pattern(kind, *dmd.size, **params),
                                            source=f"pattern:{kind}"))
        if method == "POST" and path == "/api/light":
            p = js()
            return self._send(200, dmd.light(p.get("on"), p.get("pwm")))
        if method == "POST" and path == "/api/expose":
            p = js()
            return self._send(200, dmd.expose(float(p["ms"]), p.get("dark_frames")))
        if method == "POST" and path == "/api/reinit":
            dmd.reinit()
            return self._send(200, dmd.status())
        if method == "GET" and path == "/api/log":
            return self._send(200, "\n".join(LOG_LINES).encode(), "text/plain; charset=utf-8")
        self._send(404, {"error": f"no route {method} {path}"})


class DualStackServer(ThreadingHTTPServer):
    """Listens on IPv6 and IPv4: over USB the host may only have an IPv6
    link-local route (photondmd.local -> fe80::...)."""
    address_family = socket.AF_INET6
    daemon_threads = True

    def server_bind(self):
        try:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except OSError:
            pass
        super().server_bind()


def make_server(dmd, port=8000, host=None):
    Handler.dmd = dmd
    try:
        return DualStackServer((host or "::", port), Handler)
    except OSError:  # no IPv6 on this machine
        return ThreadingHTTPServer((host or "0.0.0.0", port), Handler)
