import subprocess
import tempfile
import unittest
from pathlib import Path

from epub_to_amz3.convert import (
    CALIBRE_MISSING,
    ConversionError,
    convert_with_calibre,
    download_name,
    failure_message,
    read_title,
)
from tests.epub_factory import make_epub


class DownloadNameTests(unittest.TestCase):
    def test_uses_title_and_keeps_unicode(self):
        self.assertEqual(download_name("Nhà giả kim", "ignored.epub"), "Nhà giả kim.azw3")

    def test_removes_characters_a_kindle_disk_rejects(self):
        self.assertEqual(download_name("A/B: C*?", "ignored.epub"), "AB C.azw3")

    def test_caps_the_name_at_120_characters(self):
        name = download_name("a" * 150, "ignored.epub")
        self.assertEqual(name, f"{'a' * 120}.azw3")

    def test_blank_title_uses_the_uploaded_name(self):
        self.assertEqual(download_name(":::", "My Book.epub"), "My Book.azw3")
        self.assertEqual(download_name(None, "My Book.epub"), "My Book.azw3")

    def test_reserved_disk_name_falls_back(self):
        self.assertEqual(download_name("CON", "Notes.epub"), "Notes.azw3")

    def test_last_resort_name(self):
        self.assertEqual(download_name(None, "???.epub"), "book.azw3")


class TitleTests(unittest.TestCase):
    def test_reads_dc_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "book.epub"
            make_epub(path, "Kindred")
            self.assertEqual(read_title(path), "Kindred")

    def test_missing_title_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "book.epub"
            make_epub(path, None)
            self.assertIsNone(read_title(path))


class CalibreTests(unittest.TestCase):
    def test_command_uses_the_kindle_profile(self):
        seen = {}

        def runner(argv, **kwargs):
            seen["argv"] = argv
            seen["kwargs"] = kwargs
            Path(argv[2]).write_bytes(b"azw3")
            return subprocess.CompletedProcess(argv, 0, "", "")

        with tempfile.TemporaryDirectory() as tmp:
            epub = Path(tmp) / "in.epub"
            azw3 = Path(tmp) / "out.azw3"
            epub.write_bytes(b"epub")
            convert_with_calibre(epub, azw3, runner=runner)

        self.assertEqual(
            seen["argv"],
            ["ebook-convert", str(epub), str(azw3), "--output-profile", "kindle"],
        )
        self.assertIs(seen["kwargs"]["stdin"], subprocess.DEVNULL)
        self.assertTrue(seen["kwargs"]["capture_output"])

    def test_drm_error_is_a_clear_message(self):
        def runner(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 1, "", "DRMError: This file is locked with DRM")

        with tempfile.TemporaryDirectory() as tmp:
            epub = Path(tmp) / "in.epub"
            azw3 = Path(tmp) / "out.azw3"
            epub.write_bytes(b"epub")
            with self.assertRaises(ConversionError) as raised:
                convert_with_calibre(epub, azw3, runner=runner)
        self.assertEqual(str(raised.exception), "This EPUB has DRM and cannot be converted.")
        self.assertFalse(azw3.exists())

    def test_other_failure_keeps_one_line(self):
        message = failure_message("10% Converting input to HTML...\n", "ParseError: bad opf\n")
        self.assertEqual(message, "Conversion failed. ParseError: bad opf")

    def test_missing_executable(self):
        def runner(argv, **kwargs):
            raise FileNotFoundError(argv[0])

        with tempfile.TemporaryDirectory() as tmp:
            epub = Path(tmp) / "in.epub"
            azw3 = Path(tmp) / "out.azw3"
            epub.write_bytes(b"epub")
            with self.assertRaises(ConversionError) as raised:
                convert_with_calibre(epub, azw3, runner=runner)
        self.assertEqual(str(raised.exception), CALIBRE_MISSING)


if __name__ == "__main__":
    unittest.main()
