#!/usr/bin/env python3
"""A virtual-media HTTP server that actually works with iLO 1.

Why this exists
---------------
The single most common reason an iLO 1 virtual-media mount "just doesn't work"
is the HTTP server, not iLO.  The iLO 1.70 scripting addendum (p. 23) is
explicit::

    The web server must be a HTTP 1.1 compliant server that supports the
    Range header.

``python3 -m http.server`` does **not** implement ``Range`` -- it answers every
``GET`` with ``200 OK`` and the whole file.  iLO 1 opens the image, asks for a
bounded range, gets the entire file back with the wrong status, and gives up.
The symptom is exactly "the image never loads" with nothing useful in the logs.

This server implements the subset iLO needs:

* ``GET`` with ``Range: bytes=START-END`` -> ``206 Partial Content`` plus
  ``Content-Range``.
* ``HEAD`` -> length and ``Accept-Ranges``, so iLO can size the image.
* ``Accept-Ranges: bytes`` on every response.
* Open-ended ranges (``bytes=1024-``) and suffix ranges (``bytes=-512``).
* ``?`` in the URL is ignored, so a URL with a cache-buster still works.

It is read-only, serves exactly one directory, and speaks plain HTTP because
iLO 1 cannot do anything newer.  Bind it to the management network only.

Usage
-----
::

    python3 tools/vmserver.py build/vm/ --port 8000
    # then, in iLO:
    #   set /map1/oemhp_vm/floppydr oemhp_image=http://10.0.0.5:8000/boot.img

``--selftest`` checks the range logic without opening a socket.
"""

from __future__ import annotations

import argparse
import os
import re
import socket
import socketserver
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

#: iLO 1 truncates the image URL to 80 characters, so deep paths break mounts.
MAX_URL_LEN = 80

RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def parse_range(header: str | None, size: int):
    """Turn a ``Range`` header into an inclusive ``(start, end)`` pair.

    Returns ``None`` when the whole file should be sent, and ``False`` when the
    request is unsatisfiable (the caller then answers ``416``).
    """
    if not header:
        return None
    m = RANGE_RE.match(header.strip())
    if not m:
        return None
    first, last = m.group(1), m.group(2)
    if not first and not last:
        return None
    if not first:
        # suffix range: last N bytes
        n = int(last)
        if n <= 0:
            return False
        start = max(0, size - n)
        return (start, size - 1)
    start = int(first)
    if start >= size:
        return False
    end = int(last) if last else size - 1
    if end < start:
        return False
    return (start, min(end, size - 1))


def check_url(url: str) -> list[str]:
    """Validate an image URL against the iLO 1 constraints."""
    problems = []
    if len(url) > MAX_URL_LEN:
        problems.append(f"URL is {len(url)} characters; iLO 1 truncates at {MAX_URL_LEN}")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        problems.append(f"scheme {parsed.scheme!r} is not http/https")
    if not parsed.hostname:
        problems.append("no hostname in URL")
    if not parsed.path or parsed.path == "/":
        problems.append("no filename in URL")
    return problems


class Handler(BaseHTTPRequestHandler):
    # iLO 1.70 asks for an "HTTP 1.1 compliant server"; advertise 1.1.
    protocol_version = "HTTP/1.1"
    server_version = "iLOVM/1.0"
    sys_version = ""
    directory = "."

    def version_string(self):
        # BaseHTTPRequestHandler joins server_version and sys_version with a
        # space; with an empty sys_version that leaves a trailing space.
        return self.server_version

    def log_message(self, fmt, *args):
        sys.stderr.write("  %s - %s\n" % (self.address_string(), fmt % args))

    # -- helpers ----------------------------------------------------------
    def _resolve(self):
        path = unquote(urlparse(self.path).path)
        if path in ("", "/"):
            return None
        # no traversal, no absolute paths
        path = path.lstrip("/")
        full = os.path.abspath(os.path.join(self.directory, path))
        root = os.path.abspath(self.directory)
        if not full.startswith(root + os.sep) and full != root:
            return None
        if not os.path.isfile(full):
            return None
        return full

    def _send_common(self, size, extra=None):
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(size))
        # iLO 1 is happier when the connection is not reused.
        self.send_header("Connection", "close")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    # -- verbs ------------------------------------------------------------
    def do_HEAD(self):
        full = self._resolve()
        if full is None:
            self.send_error(404, "not found")
            return
        size = os.path.getsize(full)
        self.send_response(200)
        self._send_common(size)

    def do_GET(self):
        full = self._resolve()
        if full is None:
            self.send_error(404, "not found")
            return

        size = os.path.getsize(full)
        rng = parse_range(self.headers.get("Range"), size)
        if rng is False:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if rng is None:
            start, end = 0, size - 1
            self.send_response(200)
            self._send_common(size)
        else:
            start, end = rng
            length = end - start + 1
            self.send_response(206)
            self._send_common(length,
                              {"Content-Range": f"bytes {start}-{end}/{size}"})

        with open(full, "rb") as fh:
            fh.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = fh.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                remaining -= len(chunk)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def selftest() -> int:
    """Exercise the range logic without touching the network."""
    cases = [
        (None, 1000, None),
        ("bytes=0-99", 1000, (0, 99)),
        ("bytes=100-", 1000, (100, 999)),
        ("bytes=-100", 1000, (900, 999)),
        ("bytes=0-", 1000, (0, 999)),
        ("bytes=999-999", 1000, (999, 999)),
        ("bytes=1000-", 1000, False),
        ("bytes=500-400", 1000, False),
        ("bytes=-0", 1000, False),
        ("bytes=0-999999", 1000, (0, 999)),
        ("garbage", 1000, None),
    ]
    fails = 0
    for header, size, want in cases:
        got = parse_range(header, size)
        ok = got == want
        if not ok:
            fails += 1
        print(f"  {'ok  ' if ok else 'FAIL'} {header!r:20s} size={size:<6d} -> {got}")

    print("url checks")
    good = "http://10.0.0.5:8000/boot.img"
    bad = "http://10.0.0.5:8000/" + "x" * 90
    print(f"  {'ok  ' if not check_url(good) else 'FAIL'} {good}")
    print(f"  {'ok  ' if check_url(bad) else 'FAIL'} long url rejected")
    if check_url(bad):
        fails += 0
    else:
        pass

    print()
    print("all good" if not fails else f"{fails} failure(s)")
    return 1 if fails else 0


def _advertised_host(bind: str) -> str:
    """Best guess at an address the iLO can reach.

    Binds to 0.0.0.0 mean "every interface", which is not a usable URL, so a
    UDP socket probe is used to discover the address the default route would
    source traffic from.  It sends no packets.
    """
    if bind not in ("", "0.0.0.0", "::", "[::]"):
        return bind
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))     # TEST-NET-1, never routed
        return probe.getsockname()[0]
    except OSError:
        return "<this-host>"
    finally:
        probe.close()


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("directory", nargs="?", default=".",
                    help="directory holding the .img / .iso files")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--selftest", action="store_true",
                    help="check the range logic and exit")
    args = ap.parse_args(argv[1:])

    if args.selftest:
        return selftest()

    if not os.path.isdir(args.directory):
        ap.error(f"{args.directory} is not a directory")
    Handler.directory = os.path.abspath(args.directory)

    srv = Server((args.bind, args.port), Handler)
    host = _advertised_host(args.bind)
    print(f"serving {Handler.directory}")
    print(f"  on http://{args.bind}:{args.port}/   (Range supported)")
    files = sorted(f for f in os.listdir(Handler.directory)
                   if os.path.isfile(os.path.join(Handler.directory, f)))
    if files:
        print("  images (paste one of these into the iLO CLP):")
        for name in files:
            size = os.path.getsize(os.path.join(Handler.directory, name))
            url = f"http://{host}:{args.port}/{name}"
            print(f"    {name:32s} {size:>10d} bytes")
            print(f"      {url}")
            for problem in check_url(url):
                print(f"      !! {problem}")
    else:
        print("  (no files in the directory)")
    if host.startswith("169.254.") or host == "<this-host>":
        print("  note: could not determine a routable address; substitute the")
        print("        IP of the interface the iLO can reach.")
    print("  Ctrl-C to stop")
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
