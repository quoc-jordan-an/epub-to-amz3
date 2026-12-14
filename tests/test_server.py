import json
import os
import signal
import subprocess
import tempfile
import threading
import unittest
import urllib.parse
from http.client import HTTPConnection
from pathlib import Path

from epub_to_amz3.convert import CALIBRE_MISSING, ConversionError
from epub_to_amz3.server import (
    ALREADY_DOWNLOADED,
    BUSY,
    CHOOSE_EPUB,
    NOT_AN_EPUB,
    State,
    serve,
)
from tests.epub_factory import make_epub


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        self.lines = []
        self.server = None

    def tearDown(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        self.tmp.cleanup()

    def start(self, converter, calibre_available=True):
        state = State(
            work=self.work,
            converter=converter,
            calibre_available=calibre_available,
            reporter=lambda line, flush=True: self.lines.append(line),
        )
        self.state = state
        self.server = serve(state)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        return state

    def request(self, method, path, body=None, headers=None):
        host, port = self.server.server_address
        connection = HTTPConnection(host, port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        payload = response.read()
        status = response.status
        header_value = response.getheader("Content-Disposition")
        connection.close()
        return status, payload, header_value

    def test_listens_on_localhost_only(self):
        self.start(lambda epub, azw3: None)
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_page_offers_convert_when_calibre_is_installed(self):
        self.start(lambda epub, azw3: None)
        status, payload, _ = self.request("GET", "/")
        page = payload.decode()
        self.assertEqual(status, 200)
        self.assertIn(">Convert<", page)
        self.assertIn("Conversion is running.", page)

    def test_page_explains_when_calibre_is_missing(self):
        self.start(lambda epub, azw3: None, calibre_available=False)
        status, payload, _ = self.request("GET", "/")
        page = payload.decode()
        self.assertEqual(status, 200)
        self.assertIn(CALIBRE_MISSING, page)
        self.assertNotIn("<form", page)

    def test_empty_upload_asks_for_an_epub(self):
        self.start(lambda epub, azw3: None)
        status, payload, _ = self.request("POST", "/convert", body=b"")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(payload)["error"], CHOOSE_EPUB)
        self.assertEqual(self.lines, [CHOOSE_EPUB])

    def test_rejects_a_file_that_is_not_an_epub(self):
        def converter(epub, azw3):
            raise AssertionError("converter should not run")

        self.start(converter)
        status, payload, _ = self.request(
            "POST",
            "/convert",
            body=b"hello",
            headers={"Content-Length": "5", "X-Filename": "notes.epub"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(payload)["error"], NOT_AN_EPUB)
        self.assertFalse(self.state.epub_path.exists())

    def test_convert_then_download_once(self):
        def converter(epub, azw3):
            azw3.write_bytes(b"azw3-bytes")

        self.start(converter)
        epub = self._epub_bytes("Kindred")
        status, payload, _ = self.request(
            "POST",
            "/convert",
            body=epub,
            headers={"X-Filename": "ignored.epub", "Content-Length": str(len(epub))},
        )
        data = json.loads(payload)
        self.assertEqual(status, 200)
        self.assertEqual(data["filename"], "Kindred.azw3")
        self.assertFalse(self.state.epub_path.exists())
        self.assertEqual(self.lines, ["Converted Kindred.azw3"])

        status, payload, disposition = self.request("GET", data["url"])
        self.assertEqual(status, 200)
        self.assertEqual(payload, b"azw3-bytes")
        self.assertIn("filename*=UTF-8''Kindred.azw3", disposition)
        self.assertFalse(self.state.azw3_path.exists())

        status, payload, _ = self.request("GET", data["url"])
        self.assertEqual(status, 404)
        self.assertEqual(payload.decode(), ALREADY_DOWNLOADED)

    def test_unicode_title_is_the_download_name(self):
        def converter(epub, azw3):
            azw3.write_bytes(b"x")

        self.start(converter)
        epub = self._epub_bytes("Nhà giả kim")
        status, payload, _ = self.request(
            "POST",
            "/convert",
            body=epub,
            headers={
                "X-Filename": urllib.parse.quote("ignored.epub"),
                "Content-Length": str(len(epub)),
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(payload)["filename"], "Nhà giả kim.azw3")

    def test_drm_failure_stays_on_the_page_and_deletes_the_upload(self):
        def converter(epub, azw3):
            raise ConversionError("This EPUB has DRM and cannot be converted.")

        self.start(converter)
        epub = self._epub_bytes("Locked")
        status, payload, _ = self.request(
            "POST",
            "/convert",
            body=epub,
            headers={"X-Filename": "locked.epub", "Content-Length": str(len(epub))},
        )
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(payload)["error"], "This EPUB has DRM and cannot be converted.")
        self.assertFalse(self.state.epub_path.exists())
        self.assertFalse(self.state.azw3_path.exists())

    def test_second_conversion_is_refused_while_one_is_running(self):
        started = threading.Event()
        release = threading.Event()

        def converter(epub, azw3):
            started.set()
            release.wait(5)
            azw3.write_bytes(b"x")

        self.start(converter)
        epub = self._epub_bytes("One")
        first = {}

        def run_first():
            first["result"] = self.request(
                "POST",
                "/convert",
                body=epub,
                headers={"X-Filename": "one.epub", "Content-Length": str(len(epub))},
            )

        thread = threading.Thread(target=run_first)
        thread.start()
        self.assertTrue(started.wait(2))
        status, payload, _ = self.request(
            "POST",
            "/convert",
            body=epub,
            headers={"X-Filename": "two.epub", "Content-Length": str(len(epub))},
        )
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(payload)["error"], BUSY)
        release.set()
        thread.join(5)
        self.assertEqual(first["result"][0], 200)

    def test_starting_another_book_deletes_an_unclicked_download(self):
        def converter(epub, azw3):
            azw3.write_bytes(b"first")

        self.start(converter)
        epub = self._epub_bytes("First")
        self.request(
            "POST",
            "/convert",
            body=epub,
            headers={"X-Filename": "first.epub", "Content-Length": str(len(epub))},
        )
        self.assertTrue(self.state.azw3_path.is_file())

        started = threading.Event()
        release = threading.Event()

        def slow(epub, azw3):
            started.set()
            release.wait(5)
            azw3.write_bytes(b"second")

        self.state.converter = slow
        second = self._epub_bytes("Second")
        outcome = {}

        def run_second():
            outcome["result"] = self.request(
                "POST",
                "/convert",
                body=second,
                headers={"X-Filename": "second.epub", "Content-Length": str(len(second))},
            )

        thread = threading.Thread(target=run_second)
        thread.start()
        self.assertTrue(started.wait(2))
        self.assertFalse(self.state.azw3_path.exists())
        release.set()
        thread.join(5)
        self.assertEqual(outcome["result"][0], 200)

    def test_stopping_prints_only_the_address(self):
        env = os.environ.copy()
        env["EPUB_TO_AMZ3_NO_BROWSER"] = "1"
        root = Path(__file__).resolve().parents[1]
        proc = subprocess.Popen(
            ["/usr/bin/python3", "-m", "epub_to_amz3"],
            cwd=root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            line = proc.stdout.readline()
            self.assertRegex(line, rb"^http://127\.0\.0\.1:\d+\n$")
        finally:
            proc.send_signal(signal.SIGTERM)
            stdout, stderr = proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(stdout, b"")
        self.assertEqual(stderr, b"")

    def _epub_bytes(self, title: str) -> bytes:
        path = self.work / "source.epub"
        make_epub(path, title)
        data = path.read_bytes()
        path.unlink()
        return data


if __name__ == "__main__":
    unittest.main()
