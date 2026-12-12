"""Tests for the virtual-media HTTP server.

These pin the behaviour iLO 1 actually depends on: HTTP/1.1, real Range
support (206 with a correct Content-Range), and 416 for unsatisfiable ranges.
The earlier failure mode was a server answering 200 to every request, which
iLO cannot use.
"""

import http.client
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import vmserver

PAYLOAD = bytes(range(256)) * 4          # 1024 deterministic bytes


class RangeParsing(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(vmserver.parse_range("bytes=0-511", 1024), (0, 511))

    def test_open_ended(self):
        self.assertEqual(vmserver.parse_range("bytes=512-", 1024), (512, 1023))

    def test_suffix(self):
        self.assertEqual(vmserver.parse_range("bytes=-16", 1024), (1008, 1023))

    def test_no_range_header(self):
        self.assertIsNone(vmserver.parse_range(None, 1024))

    def test_unknown_unit_ignored(self):
        self.assertIsNone(vmserver.parse_range("items=0-10", 1024))

    def test_start_past_end_is_unsatisfiable(self):
        self.assertIs(vmserver.parse_range("bytes=2048-", 1024), False)

    def test_end_clamped(self):
        self.assertEqual(vmserver.parse_range("bytes=1000-99999", 1024),
                         (1000, 1023))

    def test_reversed_is_unsatisfiable(self):
        self.assertIs(vmserver.parse_range("bytes=900-100", 1024), False)

    def test_zero_suffix_is_unsatisfiable(self):
        self.assertIs(vmserver.parse_range("bytes=-0", 1024), False)


class UrlChecks(unittest.TestCase):
    def test_good(self):
        self.assertEqual(
            vmserver.check_url("http://192.168.1.10:8000/recovery.img"), [])

    def test_too_long(self):
        url = "http://192.168.1.10:8000/" + "a" * 100 + ".img"
        self.assertTrue(vmserver.check_url(url))

    def test_bad_scheme(self):
        self.assertTrue(vmserver.check_url("ftp://host/x.img"))

    def test_no_filename(self):
        self.assertTrue(vmserver.check_url("http://host/"))


class LiveServer(unittest.TestCase):
    """Drive a real server over TCP -- the only way to check headers."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        with open(os.path.join(cls.dir, "boot.img"), "wb") as fh:
            fh.write(PAYLOAD)
        vmserver.Handler.directory = cls.dir
        cls.srv = vmserver.Server(("127.0.0.1", 0), vmserver.Handler)
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.thread.join(timeout=5)

    def _get(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp, body

    def test_full_get(self):
        resp, body = self._get("/boot.img")
        self.assertEqual(resp.status, 200)
        self.assertEqual(body, PAYLOAD)
        self.assertEqual(resp.getheader("Accept-Ranges"), "bytes")
        self.assertEqual(resp.getheader("Content-Length"), str(len(PAYLOAD)))

    def test_http_1_1_is_advertised(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/boot.img")
        resp = conn.getresponse()
        self.assertEqual(resp.version, 11)
        conn.close()

    def test_range_returns_206_and_exact_bytes(self):
        resp, body = self._get("/boot.img", {"Range": "bytes=100-199"})
        self.assertEqual(resp.status, 206)
        self.assertEqual(body, PAYLOAD[100:200])
        self.assertEqual(resp.getheader("Content-Range"),
                         f"bytes 100-199/{len(PAYLOAD)}")
        self.assertEqual(resp.getheader("Content-Length"), "100")

    def test_range_from_zero(self):
        """iLO starts at offset 0 to read the boot sector."""
        resp, body = self._get("/boot.img", {"Range": "bytes=0-511"})
        self.assertEqual(resp.status, 206)
        self.assertEqual(body, PAYLOAD[:512])

    def test_suffix_range(self):
        resp, body = self._get("/boot.img", {"Range": "bytes=-16"})
        self.assertEqual(resp.status, 206)
        self.assertEqual(body, PAYLOAD[-16:])

    def test_unsatisfiable_range(self):
        resp, _ = self._get("/boot.img", {"Range": "bytes=99999-"})
        self.assertEqual(resp.status, 416)
        self.assertEqual(resp.getheader("Content-Range"),
                         f"bytes */{len(PAYLOAD)}")

    def test_head_has_length_but_no_body(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("HEAD", "/boot.img")
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("Content-Length"), str(len(PAYLOAD)))
        self.assertEqual(resp.read(), b"")
        conn.close()

    def test_missing_file_is_404(self):
        resp, _ = self._get("/nope.img")
        self.assertEqual(resp.status, 404)

    def test_path_traversal_blocked(self):
        resp, _ = self._get("/../../etc/passwd")
        self.assertIn(resp.status, (403, 404))

    def test_server_header_has_no_trailing_space(self):
        resp, _ = self._get("/boot.img")
        self.assertEqual(resp.getheader("Server"), "iLOVM/1.0")


class AdvertisedHost(unittest.TestCase):
    def test_explicit_bind_is_echoed(self):
        self.assertEqual(vmserver._advertised_host("10.0.0.5"), "10.0.0.5")

    def test_wildcard_returns_something_usable(self):
        host = vmserver._advertised_host("0.0.0.0")
        self.assertTrue(host)
        self.assertNotIn(" ", host)


if __name__ == "__main__":
    unittest.main(verbosity=2)
