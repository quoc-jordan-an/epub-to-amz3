import os
import re
import subprocess
import zipfile
from pathlib import Path
from xml.etree import ElementTree

CALIBRE_MISSING = (
    "Calibre is not installed. Install it with sudo apt install calibre, "
    "then start this command again."
)

_ILLEGAL = set('\\/:*?"<>|')
_RESERVED = {"CON", "PRN", "AUX", "NUL"}
_RESERVED.update(f"COM{i}" for i in range(1, 10))
_RESERVED.update(f"LPT{i}" for i in range(1, 10))
_NAME_LIMIT = 120


class ConversionError(Exception):
    pass


def download_name(title: str | None, upload_name: str) -> str:
    stem = _usable(title)
    if not stem:
        stem = _usable(Path(upload_name).stem)
    if not stem:
        stem = "book"
    return f"{stem}.azw3"


def looks_like_epub(path: Path) -> bool:
    if not zipfile.is_zipfile(path):
        return False
    try:
        with zipfile.ZipFile(path) as archive:
            return any(name.lower() == "meta-inf/container.xml" for name in archive.namelist())
    except zipfile.BadZipFile:
        return False


def has_epub_extension(upload_name: str) -> bool:
    return Path(upload_name).suffix.lower() == ".epub"


def read_title(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as archive:
            container_name = next(
                name for name in archive.namelist() if name.lower() == "meta-inf/container.xml"
            )
            container = ElementTree.fromstring(archive.read(container_name))
            opf_name = None
            for element in container.iter():
                if element.tag.rsplit("}", 1)[-1] == "rootfile":
                    opf_name = element.attrib.get("full-path")
                    break
            if not opf_name:
                return None
            opf = ElementTree.fromstring(archive.read(opf_name))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, StopIteration, OSError):
        return None
    for element in opf.iter():
        if element.tag.rsplit("}", 1)[-1] != "title":
            continue
        text = "".join(element.itertext()).strip()
        if text:
            return text
    return None


def failure_message(stdout: str, stderr: str) -> str:
    text = f"{stdout}\n{stderr}"
    if re.search(r"\bdrm\b", text, re.IGNORECASE):
        return "This EPUB has DRM and cannot be converted."
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line or re.match(r"^\d+%", line):
            continue
        if len(line) > 300:
            line = line[:300].rstrip()
        return f"Conversion failed. {line}"
    return "Conversion failed."


def convert_with_calibre(epub: Path, azw3: Path, runner=subprocess.run) -> None:
    argv = [
        "ebook-convert",
        os.fspath(epub),
        os.fspath(azw3),
        "--output-profile",
        "kindle",
    ]
    try:
        proc = runner(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    except FileNotFoundError as exc:
        raise ConversionError(CALIBRE_MISSING) from exc
    if proc.returncode != 0 or not azw3.is_file() or azw3.stat().st_size == 0:
        if azw3.exists():
            azw3.unlink()
        raise ConversionError(failure_message(proc.stdout or "", proc.stderr or ""))


def _usable(raw: str | None) -> str:
    if not raw:
        return ""
    kept = []
    for char in raw:
        if ord(char) < 32 or char in _ILLEGAL:
            continue
        kept.append(char)
    text = "".join(kept).strip(" \t.")
    text = text[:_NAME_LIMIT].strip(" \t.")
    if text.upper() in _RESERVED:
        return ""
    return text
