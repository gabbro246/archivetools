import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from archivetools import UNSUPPORTED_FILE_MESSAGE


class UnsupportedFileMessageTests(unittest.TestCase):
    def assert_standard_message(self, captured):
        self.assertEqual(
            [UNSUPPORTED_FILE_MESSAGE],
            [record.getMessage() for record in captured.records],
        )

    def test_media_commands_use_same_message_for_selected_non_media_file(self):
        from archivetools import (
            checkmediacorruption,
            deleteduplicates,
            organizebydate,
            setdates,
        )

        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "notes.txt"
            source.write_bytes(b"notes")

            with self.assertLogs(level="WARNING") as captured:
                organizebydate.organize_files(
                    str(source), "default", False, 0, lambda date: "unused"
                )
            self.assert_standard_message(captured)

            with self.assertLogs(level="WARNING") as captured:
                deleteduplicates.process_file(str(source))
            self.assert_standard_message(captured)

            with self.assertLogs(level="WARNING") as captured:
                checkmediacorruption.check_media_files(str(source))
            self.assert_standard_message(captured)

            with (
                mock.patch.object(sys, "argv", ["setdates", str(source)]),
                mock.patch("archivetools.RunSummary.emit_lines"),
                self.assertLogs(level="WARNING") as captured,
            ):
                setdates.main()
            self.assert_standard_message(captured)


if __name__ == "__main__":
    unittest.main()
