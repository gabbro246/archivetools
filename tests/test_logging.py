import logging
import re
import unittest
from unittest import mock

from colorama import Fore

from archivetools import ColoredFormatter, RunSummary


ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")


def _record(level, message, target="Folder/Subfolder", details=None):
    record = logging.LogRecord(
        name="test",
        level=level,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=(),
        exc_info=None,
    )
    record.target = target
    if details is not None:
        record.details = details
    return record


class ColoredFormatterTests(unittest.TestCase):
    def setUp(self):
        self.formatter = ColoredFormatter()

    def test_common_level_labels_are_short_and_aligned(self):
        cases = (
            (logging.INFO, "[INFO]  "),
            (logging.WARNING, "[WARN]  "),
            (logging.ERROR, "[ERROR] "),
        )

        for level, prefix in cases:
            with self.subTest(level=level):
                rendered = self.formatter.format(_record(level, "result"))
                plain = ANSI_ESCAPE.sub("", rendered)
                self.assertEqual(
                    f"{prefix}Folder/Subfolder:\tresult",
                    plain,
                )

    def test_details_use_tree_layout_and_individual_colors(self):
        rendered = self.formatter.format(
            _record(
                logging.ERROR,
                "6 checked",
                details=[
                    (logging.WARNING, "SKIPPED: .db, .pdf"),
                    (logging.WARNING, "DAMAGED: image.jpg"),
                    (logging.ERROR, "CORRUPT: broken.jpg"),
                ],
            )
        )
        lines = rendered.splitlines()

        self.assertEqual(
            [
                "[ERROR] Folder/Subfolder:\t6 checked",
                "  ├── SKIPPED: .db, .pdf",
                "  ├── DAMAGED: image.jpg",
                "  └── CORRUPT: broken.jpg",
            ],
            [ANSI_ESCAPE.sub("", line) for line in lines],
        )
        self.assertTrue(lines[0].startswith(Fore.RED))
        self.assertTrue(lines[1].startswith(Fore.YELLOW))
        self.assertTrue(lines[2].startswith(Fore.YELLOW))
        self.assertTrue(lines[3].startswith(Fore.RED))


    def test_summary_starts_on_a_new_line_without_a_level_label(self):
        first = _record(logging.INFO, "Scanned 10 files", target="SUMMARY")
        first.summary = True
        first.summary_first = True

        rendered = ANSI_ESCAPE.sub("", self.formatter.format(first))

        self.assertEqual("\nSUMMARY:\tScanned 10 files", rendered)
        self.assertNotIn("[INFO]", rendered)

        following = _record(logging.INFO, "Second summary line", target="SUMMARY")
        following.summary = True
        following.summary_first = False

        rendered = ANSI_ESCAPE.sub("", self.formatter.format(following))

        self.assertEqual("SUMMARY:\tSecond summary line", rendered)

    def test_run_summary_marks_only_its_first_human_line_for_spacing(self):
        summary = RunSummary()

        with mock.patch("archivetools.logging.log") as log:
            with mock.patch("archivetools.logging.debug"):
                summary.emit_lines(["First", "Second"])

        self.assertEqual(
            [
                mock.call(
                    logging.INFO,
                    "First",
                    extra={
                        "target": "SUMMARY",
                        "summary": True,
                        "summary_first": True,
                    },
                ),
                mock.call(
                    logging.INFO,
                    "Second",
                    extra={
                        "target": "SUMMARY",
                        "summary": True,
                        "summary_first": False,
                    },
                ),
            ],
            log.call_args_list,
        )


if __name__ == "__main__":
    unittest.main()
