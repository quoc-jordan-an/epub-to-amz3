import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from epub_to_amz3.convert import (
    CALIBRE_MISSING,
    ConversionError,
    convert_with_calibre,
    download_name,
    has_epub_extension,
    looks_like_epub,
    read_title,
)

CHOOSE_EPUB = "Choose an EPUB file."
NOT_AN_EPUB = "This file is not an EPUB."
BUSY = "A conversion is already running."
ALREADY_DOWNLOADED = "This AZW3 was already downloaded. Convert the EPUB again."
FAILED = "Conversion failed."


def render_page(calibre_available: bool) -> str:
    if calibre_available:
        main = _FORM
    else:
        main = f'<p id="status" role="status">{_escape(CALIBRE_MISSING)}</p>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>EPUB to AZW3</title>
<style>
  body {{
    font-family: system-ui, sans-serif;
    line-height: 1.45;
    max-width: 36rem;
    margin: 3rem auto;
    padding: 0 1.25rem;
    color: #1c1917;
    background: #fafaf9;
  }}
  h1 {{ font-size: 1.5rem; margin-bottom: 0.25rem; }}
  form {{ display: flex; flex-direction: column; align-items: flex-start; gap: 0.75rem; }}
  button {{ font: inherit; padding: 0.4rem 0.9rem; }}
  #status {{ min-height: 1.45em; }}
  a {{ font-weight: 600; }}
</style>
</head>
<body>
  <h1>EPUB to AZW3</h1>
  <p>Upload an EPUB and download an AZW3 to copy onto your Kindle.</p>
  {main}
  <noscript><p>This page needs JavaScript.</p></noscript>
</body>
</html>
"""


_FORM = """
  <form id="form">
    <label>EPUB <input id="file" type="file" accept=".epub,application/epub+zip"></label>
    <button id="button" type="submit">Convert</button>
  </form>
  <p id="status" role="status"></p>
  <p id="download"></p>
  <script>
    const form = document.getElementById("form");
    const fileInput = document.getElementById("file");
    const button = document.getElementById("button");
    const status = document.getElementById("status");
    const download = document.getElementById("download");

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const file = fileInput.files && fileInput.files[0];
      download.replaceChildren();
      if (!file) {
        status.textContent = "Choose an EPUB file.";
        return;
      }
      fileInput.disabled = true;
      button.disabled = true;
      status.textContent = "Conversion is running.";
      try {
        const response = await fetch("/convert", {
          method: "POST",
          headers: { "X-Filename": encodeURIComponent(file.name) },
          body: file,
        });
        const data = await response.json();
        if (!response.ok || !data.ok) {
          status.textContent = data.error || "Conversion failed.";
          return;
        }
        status.textContent = "Your AZW3 is ready.";
        const link = document.createElement("a");
        link.href = data.url;
        link.textContent = data.filename;
        link.addEventListener("click", (clickEvent) => {
          clickEvent.preventDefault();
          if (link.dataset.used === "1") return;
          link.dataset.used = "1";
          fetch(data.url).then(async (fileResponse) => {
            if (!fileResponse.ok) {
              status.textContent = (await fileResponse.text()) || "The download failed.";
              link.remove();
              return;
            }
            const blob = await fileResponse.blob();
            const objectUrl = URL.createObjectURL(blob);
            const saver = document.createElement("a");
            saver.href = objectUrl;
            saver.download = data.filename;
            document.body.appendChild(saver);
            saver.click();
            saver.remove();
            URL.revokeObjectURL(objectUrl);
            link.remove();
            fileInput.value = "";
            status.textContent = "Saved. Copy the AZW3 onto your Kindle over USB.";
          }).catch(() => {
            link.dataset.used = "0";
            status.textContent = "The download failed.";
          });
        });
        download.replaceChildren(link);
      } catch (error) {
        status.textContent = "Conversion failed.";
      } finally {
        fileInput.disabled = false;
        button.disabled = false;
      }
    });
  </script>
"""


class State:
    def __init__(self, work: Path, converter, calibre_available: bool, reporter=print):
        self.work = work
        self.converter = converter
        self.calibre_available = calibre_available
        self.reporter = reporter
        self.lock = threading.Lock()
        self.converting = False
        self.sending = False
        self.ready_path: Path | None = None
        self.ready_name: str | None = None
        self.token: str | None = None
        self.epub_path = work / "book.epub"
        self.azw3_path = work / "book.azw3"

    def report(self, line: str) -> None:
        self.reporter(line, flush=True)

    def discard_ready(self) -> None:
        if self.ready_path is not None and self.ready_path.exists():
            self.ready_path.unlink()
        self.ready_path = None
        self.ready_name = None
        self.token = None
        self.sending = False

    def start_conversion(self, upload_name: str, body: bytes) -> tuple[int, dict]:
        if not self.calibre_available:
            self.report(CALIBRE_MISSING)
            return 400, {"ok": False, "error": CALIBRE_MISSING}
        if not body:
            self.report(CHOOSE_EPUB)
            return 400, {"ok": False, "error": CHOOSE_EPUB}
        with self.lock:
            if self.converting:
                self.report(BUSY)
                return 409, {"ok": False, "error": BUSY}
            self.converting = True
            self.discard_ready()
        success = False
        try:
            self.epub_path.write_bytes(body)
            if not has_epub_extension(upload_name) or not looks_like_epub(self.epub_path):
                raise ConversionError(NOT_AN_EPUB)
            filename = download_name(read_title(self.epub_path), upload_name)
            self.converter(self.epub_path, self.azw3_path)
            token = _token()
            with self.lock:
                self.ready_path = self.azw3_path
                self.ready_name = filename
                self.token = token
            success = True
            self.report(f"Converted {filename}")
            return 200, {"ok": True, "filename": filename, "url": f"/download/{token}"}
        except ConversionError as exc:
            message = str(exc) or FAILED
            self.report(message)
            return 400, {"ok": False, "error": message}
        except Exception:
            self.report(FAILED)
            return 400, {"ok": False, "error": FAILED}
        finally:
            if self.epub_path.exists():
                self.epub_path.unlink()
            if not success and self.azw3_path.exists():
                self.azw3_path.unlink()
            with self.lock:
                self.converting = False

    def open_download(self, token: str) -> tuple[Path, str] | None:
        with self.lock:
            if self.sending or token != self.token or self.ready_path is None or self.ready_name is None:
                return None
            if not self.ready_path.is_file():
                self.discard_ready()
                return None
            self.sending = True
            return self.ready_path, self.ready_name

    def finish_download(self, ok: bool) -> None:
        with self.lock:
            self.sending = False
            if ok:
                if self.ready_path is not None and self.ready_path.exists():
                    self.ready_path.unlink()
                self.ready_path = None
                self.ready_name = None
                self.token = None


def make_handler(state: State):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path == "/":
                body = render_page(state.calibre_available).encode()
                self._send(200, "text/html; charset=utf-8", body)
                return
            if path.startswith("/download/"):
                token = urllib.parse.unquote(path.removeprefix("/download/"))
                opened = state.open_download(token)
                if opened is None:
                    self._send(404, "text/plain; charset=utf-8", ALREADY_DOWNLOADED.encode())
                    return
                file_path, filename = opened
                try:
                    payload = file_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Content-Disposition", _content_disposition(filename))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(payload)
                except Exception:
                    state.finish_download(False)
                    return
                state.finish_download(True)
                return
            self._send(404, "text/plain; charset=utf-8", b"Not found")

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            if path != "/convert":
                self._send(404, "text/plain; charset=utf-8", b"Not found")
                return
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length > 0 else b""
            upload_name = _upload_name(self.headers.get("X-Filename"))
            status, payload = state.start_conversion(upload_name, body)
            self._send(status, "application/json; charset=utf-8", json.dumps(payload).encode())

        def log_message(self, fmt, *args):
            return

        def _send(self, status: int, content_type: str, body: bytes):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    return Handler


def serve(state: State) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    server.daemon_threads = True
    return server


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="epub-to-amz3-"))
    state = State(
        work=work,
        converter=convert_with_calibre,
        calibre_available=shutil.which("ebook-convert") is not None,
    )
    server = serve(state)

    def stop(signum, frame):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    host, port = server.server_address
    url = f"http://{host}:{port}"
    print(url, flush=True)
    threading.Thread(target=_open_browser, args=(url,), daemon=True).start()
    try:
        server.serve_forever()
    finally:
        server.server_close()
        shutil.rmtree(work, ignore_errors=True)


def _open_browser(url: str) -> None:
    if os.environ.get("EPUB_TO_AMZ3_NO_BROWSER"):
        return
    windows = Path("/mnt/c/Windows/System32/cmd.exe")
    if windows.is_file():
        try:
            completed = subprocess.run(
                [os.fspath(windows), "/c", "start", url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            if completed.returncode == 0:
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
    _open_with_webbrowser(url)


def _open_with_webbrowser(url: str) -> None:
    try:
        saved = os.dup(2)
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 2)
        try:
            webbrowser.open(url)
        finally:
            os.dup2(saved, 2)
            os.close(saved)
            os.close(devnull)
    except OSError:
        return


def _token() -> str:
    import secrets

    return secrets.token_urlsafe(16)


def _upload_name(header: str | None) -> str:
    if not header:
        return "book.epub"
    name = urllib.parse.unquote(header).replace("\\", "/").split("/")[-1]
    name = name.replace("\x00", "").strip()
    return name or "book.epub"


def _content_disposition(filename: str) -> str:
    ascii_name = "".join(char if 32 < ord(char) < 127 and char not in '"\\' else "_" for char in filename)
    encoded = urllib.parse.quote(filename)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
