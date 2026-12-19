import io
import logging
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from archivetools import ColoredFormatter
from archivetools import checkmediacorruption as checker


class ScanLoggingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.target = self.base / "Media photos"
        self.target.mkdir()
        self.output = self.base / "logs"
        self.output.mkdir()
        previous_cwd = os.getcwd()
        os.chdir(self.output)
        self.addCleanup(os.chdir, previous_cwd)
        self.logger = logging.getLogger()
        previous_level = self.logger.level
        self.addCleanup(self.logger.setLevel, previous_level)
        self.console = io.StringIO()
        handler = logging.StreamHandler(self.console)
        handler.setFormatter(ColoredFormatter())
        self.logger.addHandler(handler)
        self.addCleanup(self.logger.removeHandler, handler)
        self.stem = "archivetools_checkmediacorruption_Media photos_20261219084500"

    def run_scan(self, *flags, target=None):
        with mock.patch.object(sys, "argv", [
            "checkmediacorruption", str(target or self.target), *flags,
        ]):
            with mock.patch.object(checker, "datetime") as clock:
                clock.now.return_value = datetime(2026, 12, 19, 8, 45, 0)
                checker.main()

    def log(self, suffix=""):
        return self.output / f"{self.stem}{suffix}.log"

    def populate(self):
        results = {
            "good.jpg": checker.ValidationStatus.OK,
            "bad.jpg": checker.ValidationStatus.CORRUPT,
            "damaged.jpg": checker.ValidationStatus.READABLE_DAMAGED,
            "notes.pdf": checker.ValidationStatus.UNSUPPORTED,
            "unreadable.jpg": checker.ValidationStatus.ERROR,
        }
        for name in results:
            (self.target / name).write_bytes(b"test")
        return lambda path: (results[Path(path).name], "")

    def test_default_log_matches_console_and_starts_with_full_path(self):
        validate = self.populate()
        with mock.patch.object(checker, "validate_media_file", side_effect=validate):
            with mock.patch.object(checker.time, "monotonic", side_effect=[100, 165]):
                self.run_scan()

        console = re.sub(r"\x1b\[[0-9;]*m", "", self.console.getvalue())
        self.assertEqual(str(self.target) + "\n\n" + console, self.log().read_text())
        self.assertIn("5 checked in 00:01:05", console)
        self.assertIn("SKIPPED: .pdf", console)
        self.assertIn("CORRUPT: bad.jpg", console)
        self.assertIn("SUMMARY:\tScanned 5 files", console)
        self.assertEqual([self.log()], list(self.output.iterdir()))
        self.assertFalse(list(self.target.glob("*.log")))

    def test_split_logs_contain_only_absolute_paths_and_keep_console_details(self):
        validate = self.populate()
        with mock.patch.object(checker, "validate_media_file", side_effect=validate):
            self.run_scan("--split-logs", "--verbose")

        text = self.log().read_text()
        for category, name in (
            ("CORRUPT", "bad.jpg"), ("DAMAGED", "damaged.jpg"),
            ("SKIPPED", "notes.pdf"), ("ERROR", "unreadable.jpg"),
        ):
            self.assertEqual(str(self.target / name) + "\n", self.log("_" + category).read_text())
            self.assertNotIn(name, text)
            self.assertNotIn(category + ":", text)
        self.assertIn("SUMMARY:\tScanned 5 files", text)
        self.assertIn("CORRUPT: bad.jpg", self.console.getvalue())
        self.assertIn("SKIPPED: .pdf", self.console.getvalue())

    def test_logs_are_readable_after_each_folder_before_next_folder_finishes(self):
        for folder in ("first", "second"):
            (self.target / folder).mkdir()
            (self.target / folder / "bad.jpg").write_bytes(b"bad")
        visited = []

        def validate(path):
            if visited:
                self.assertIn("1 checked in", self.log().read_text())
                self.assertNotIn("SUMMARY:", self.log().read_text())
                self.assertEqual(visited[0] + "\n", self.log("_CORRUPT").read_text())
            visited.append(path)
            return checker.ValidationStatus.CORRUPT, ""

        with mock.patch.object(checker, "validate_media_file", side_effect=validate):
            self.run_scan("--split-logs")
        self.assertEqual(2, len(visited))
        self.assertEqual(visited, self.log("_CORRUPT").read_text().splitlines())

    def test_repeated_start_time_does_not_overwrite_logs_or_category_files(self):
        self.log("_DAMAGED").write_text("existing\n")
        self.run_scan("--split-logs")
        self.run_scan("--split-logs")
        self.assertEqual("existing\n", self.log("_DAMAGED").read_text())
        self.assertFalse(self.log().exists())
        self.assertIn("Scanned 0 files", self.log("_1").read_text())
        self.assertIn("Scanned 0 files", self.log("_2").read_text())
        self.assertEqual("", self.log("_1_CORRUPT").read_text())

    def test_scanning_working_directory_excludes_current_logs(self):
        os.chdir(self.target)
        self.output = self.target
        (self.target / "track.gpx").write_text("<gpx />")
        self.run_scan("--split-logs", target=".")
        self.assertIn("Scanned 1 files", self.log().read_text())
        self.assertEqual("", self.log("_SKIPPED").read_text())

    def test_file_target_uses_parent_folder_name_and_logs_only_selected_file(self):
        selected = self.target / "selected.gpx"
        selected.write_text("<gpx />")
        (self.target / "ignored.pdf").write_bytes(b"test")
        self.run_scan(target=selected)
        text = self.log().read_text()
        self.assertTrue(text.startswith(str(selected) + "\n\n"))
        self.assertIn("Scanned 1 files", text)
        self.assertNotIn("ignored.pdf", text)

    def test_move_logs_original_absolute_paths(self):
        validate = self.populate()
        with mock.patch.object(checker, "validate_media_file", side_effect=validate):
            self.run_scan("--split-logs", "--move")
        self.assertEqual(str(self.target / "bad.jpg") + "\n", self.log("_CORRUPT").read_text())
        self.assertTrue((self.target / "CORRUPT" / "bad.jpg").exists())
        self.assertIn("Moved 2 flagged files", self.log().read_text())

    def test_interruption_closes_logs_and_removes_handler(self):
        (self.target / "first.jpg").write_bytes(b"test")
        before = list(self.logger.handlers)
        streams = []
        original_open = open

        def track_open(*args, **kwargs):
            stream = original_open(*args, **kwargs)
            streams.append(stream)
            return stream

        with mock.patch.object(checker, "open", side_effect=track_open):
            with mock.patch.object(checker, "validate_media_file", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    self.run_scan("--split-logs")
        self.assertEqual(before, self.logger.handlers)
        self.assertTrue(all(stream.closed for stream in streams))
        self.assertTrue(self.log().read_text().startswith(str(self.target)))

    def test_unwritable_logs_fail_before_scanning(self):
        with mock.patch.object(checker, "open", side_effect=PermissionError("read-only directory")):
            with mock.patch.object(checker, "validate_media_file") as validate:
                with mock.patch.object(sys, "stderr", io.StringIO()) as stderr:
                    with self.assertRaises(SystemExit) as stopped:
                        self.run_scan()
        self.assertEqual(1, stopped.exception.code)
        self.assertIn("read-only directory", stderr.getvalue())
        validate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
