import importlib
import io
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from archivetools import resolve_target, UNSUPPORTED_FILE_MESSAGE


COMMANDS = (
    "checkmediacorruption",
    "cleanup",
    "convertfolderstozips",
    "convertzipstofolders",
    "deleteduplicates",
    "flattenfolder",
    "organizebydate",
    "setdates",
)


class TargetInterfaceTests(unittest.TestCase):
    def test_every_command_uses_one_positional_target(self):
        for command in COMMANDS:
            module = importlib.import_module(f"archivetools.{command}")
            output = io.StringIO()
            with self.subTest(command=command):
                with mock.patch.object(sys, "argv", [command, "--help"]):
                    with redirect_stdout(output), redirect_stderr(output):
                        with self.assertRaises(SystemExit) as stopped:
                            module.main()
                self.assertEqual(0, stopped.exception.code)
                help_text = output.getvalue()
                self.assertIn("target", help_text.lower())
                self.assertNotIn("--folder", help_text)

    def test_resolve_target_detects_file_folder_and_missing_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            file_path = folder / "photo.jpg"
            file_path.write_bytes(b"photo")
            self.assertEqual(
                ("file", str(file_path.resolve())), resolve_target(str(file_path))
            )
            self.assertEqual(
                ("folder", str(folder.resolve())), resolve_target(str(folder))
            )
            with self.assertRaisesRegex(ValueError, "does not exist"):
                resolve_target(str(folder / "missing"))

    def test_cleanup_file_does_not_touch_siblings(self):
        from archivetools import cleanup

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            target = folder / "empty.txt"
            sibling = folder / "other.txt"
            target.write_bytes(b"")
            sibling.write_bytes(b"")
            cleanup.cleanup_file(str(target))
            self.assertFalse(target.exists())
            self.assertTrue(sibling.exists())

    def test_cleanup_file_removes_only_newly_empty_parent_directories(self):
        from archivetools import cleanup

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            unrelated = root / "unrelated"
            source.mkdir()
            unrelated.mkdir()
            target = source / "empty.txt"
            target.write_bytes(b"")

            cleanup.cleanup_file(str(target))

            self.assertFalse(source.exists())
            self.assertTrue(unrelated.exists())

    def test_flatten_file_moves_only_target_one_level_up(self):
        from archivetools import flattenfolder

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            nested = root / "nested"
            nested.mkdir()
            target = nested / "selected.jpg"
            sibling = nested / "other.jpg"
            target.write_bytes(b"selected")
            sibling.write_bytes(b"other")
            flattenfolder.flatten_file(str(target), rename_files=False)
            self.assertEqual(b"selected", (root / "selected.jpg").read_bytes())
            self.assertTrue(sibling.exists())

    def test_flatten_file_removes_emptied_source_folder(self):
        from archivetools import flattenfolder

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            target = source / "selected.jpg"
            target.write_bytes(b"selected")

            flattenfolder.flatten_file(str(target), rename_files=False)

            self.assertEqual(b"selected", (root / "selected.jpg").read_bytes())
            self.assertFalse(source.exists())

    def test_organize_file_does_not_process_siblings(self):
        import datetime
        from archivetools import organizebydate

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            target = folder / "selected.jpg"
            sibling = folder / "other.jpg"
            target.write_bytes(b"selected")
            sibling.write_bytes(b"other")
            selected_date = ("Filename", datetime.datetime(2024, 1, 2, 12, 0))
            with mock.patch.object(organizebydate, "get_dates_from_file", return_value={}):
                with mock.patch.object(organizebydate, "select_date", return_value=selected_date):
                    organizebydate.organize_files(
                        str(target), "default", False, 0, lambda date: "20240102"
                    )
            self.assertTrue((folder / "20240102" / "selected.jpg").exists())
            self.assertTrue(sibling.exists())

    def test_duplicate_file_mode_deletes_every_nonpreferred_copy(self):
        from archivetools import deleteduplicates

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            target = folder / "selected.jpg"
            keeper = folder / "keeper.jpg"
            other = folder / "other.jpg"
            for path in (target, keeper, other):
                path.write_bytes(b"identical")
            with mock.patch.object(
                deleteduplicates, "prioritize_file", return_value=str(keeper)
            ):
                deleteduplicates.process_file(str(target))
            self.assertFalse(target.exists())
            self.assertTrue(keeper.exists())
            self.assertFalse(other.exists())

    def test_duplicate_file_mode_tie_break_does_not_favor_selected_file(self):
        import datetime
        from archivetools import deleteduplicates

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            preferred = folder / "a.jpg"
            selected = folder / "b.jpg"
            other = folder / "c.jpg"
            for path in (preferred, selected, other):
                path.write_bytes(b"identical")
            tied_date = datetime.datetime(2024, 1, 2, 12, 0)

            with (
                mock.patch.object(
                    deleteduplicates,
                    "get_dates_from_file",
                    return_value={"Modified": tied_date},
                ),
                mock.patch.object(
                    deleteduplicates,
                    "select_date",
                    return_value=("Modified", tied_date),
                ),
            ):
                deleteduplicates.process_file(str(selected))

            self.assertTrue(preferred.exists())
            self.assertFalse(selected.exists())
            self.assertFalse(other.exists())

    def test_duplicate_dry_run_reports_same_plan_for_file_and_folder_targets(self):
        from archivetools import deleteduplicates

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            selected = folder / "selected.jpg"
            keeper = folder / "keeper.jpg"
            other = folder / "other.jpg"
            for path in (selected, keeper, other):
                path.write_bytes(b"identical")

            with mock.patch.object(
                deleteduplicates, "prioritize_file", return_value=str(keeper)
            ):
                with self.assertLogs(level="INFO") as folder_logs:
                    deleteduplicates.process_folder(str(folder), dry_run=True)
                with self.assertLogs(level="INFO") as file_logs:
                    deleteduplicates.process_file(str(selected), dry_run=True)

            folder_plan = [
                record.getMessage()
                for record in folder_logs.records
                if record.getMessage().startswith("Would delete duplicate")
            ]
            file_plan = [
                record.getMessage()
                for record in file_logs.records
                if record.getMessage().startswith("Would delete duplicate")
            ]
            self.assertEqual(folder_plan, file_plan)
            self.assertEqual(2, len(file_plan))
            self.assertTrue(all(path.exists() for path in (selected, keeper, other)))

    def test_corruption_file_mode_validates_only_selected_file(self):
        from archivetools import checkmediacorruption

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            target = folder / "selected.jpg"
            sibling = folder / "other.jpg"
            target.write_bytes(b"selected")
            sibling.write_bytes(b"other")
            with mock.patch.object(
                checkmediacorruption, "validate_media_file",
                return_value=(checkmediacorruption.ValidationStatus.OK, ""),
            ) as validator:
                checkmediacorruption.check_media_files(str(target))
            validator.assert_called_once_with(str(target))

    def test_setdates_file_mode_dispatches_only_selected_file(self):
        import datetime
        from archivetools import setdates

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            target = folder / "selected.jpg"
            sibling = folder / "other.jpg"
            target.write_bytes(b"selected")
            sibling.write_bytes(b"other")
            selected_date = ("Filename", datetime.datetime(2024, 1, 2, 12, 0))
            with (
                mock.patch.object(sys, "argv", ["setdates", str(target), "--dry-run"]),
                mock.patch.object(setdates, "get_dates_from_file", return_value={}),
                mock.patch.object(setdates, "select_date", return_value=selected_date),
                mock.patch.object(setdates, "set_selected_date") as setter,
                mock.patch("archivetools.RunSummary.emit_lines"),
            ):
                setdates.main()
            setter.assert_called_once()
            self.assertEqual(str(target), setter.call_args.args[0])
            self.assertTrue(sibling.exists())

    def test_zip_rejects_file_target(self):
        from archivetools import convertfolderstozips

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "notes.txt"
            source.write_bytes(b"notes")
            args = SimpleNamespace(aes256=None, verbose=False)

            with self.assertRaisesRegex(ValueError, UNSUPPORTED_FILE_MESSAGE):
                convertfolderstozips.zip_and_verify(args, str(source))

            output = io.StringIO()
            with mock.patch.object(sys, "argv", ["convertfolderstozips", str(source)]):
                with redirect_stderr(output):
                    with self.assertRaises(SystemExit) as stopped:
                        convertfolderstozips.main()
            self.assertEqual(2, stopped.exception.code)
            self.assertIn(UNSUPPORTED_FILE_MESSAGE, output.getvalue())
            self.assertTrue(source.exists())
            self.assertFalse((folder / "notes.txt.zip").exists())

    def test_unzip_file_mode_removes_verified_archive(self):
        from archivetools import convertzipstofolders

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            archive = folder / "bundle.zip"
            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr("inside.txt", b"inside")
            args = SimpleNamespace(aes256=None, verbose=False)
            with mock.patch("archivetools.RunSummary.emit_lines"):
                convertzipstofolders.unzip_and_verify(args, "file", str(archive))
            self.assertFalse(archive.exists())
            self.assertEqual(b"inside", (folder / "bundle" / "inside.txt").read_bytes())

    def test_unzip_rejects_non_zip_file_target(self):
        from archivetools import convertzipstofolders

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "notes.txt"
            source.write_bytes(b"notes")
            args = SimpleNamespace(aes256=None, verbose=False)

            with self.assertRaisesRegex(ValueError, UNSUPPORTED_FILE_MESSAGE):
                convertzipstofolders.unzip_and_verify(args, "file", str(source))

            output = io.StringIO()
            with mock.patch.object(sys, "argv", ["convertzipstofolders", str(source)]):
                with redirect_stderr(output):
                    with self.assertRaises(SystemExit) as stopped:
                        convertzipstofolders.main()
            self.assertEqual(2, stopped.exception.code)
            self.assertIn(UNSUPPORTED_FILE_MESSAGE, output.getvalue())
            self.assertTrue(source.exists())
            self.assertFalse((folder / "notes").exists())

    def test_zip_folder_mode_still_removes_verified_source_folder(self):
        from archivetools import convertfolderstozips

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "album"
            source.mkdir()
            (source / "photo.jpg").write_bytes(b"photo")
            args = SimpleNamespace(aes256=None, verbose=False)
            with mock.patch("archivetools.RunSummary.emit_lines"):
                convertfolderstozips.zip_and_verify(args, str(folder))
            self.assertFalse(source.exists())
            self.assertTrue((folder / "album.zip").exists())

    def test_zip_folder_mode_ignores_hidden_subfolders(self):
        from archivetools import convertfolderstozips

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            visible = folder / "album"
            hidden = folder / ".stfolder"
            visible.mkdir()
            hidden.mkdir()
            (visible / "photo.jpg").write_bytes(b"photo")
            (hidden / "marker").write_bytes(b"marker")
            args = SimpleNamespace(aes256=None, verbose=False)

            with mock.patch("archivetools.RunSummary.emit_lines"):
                convertfolderstozips.zip_and_verify(args, str(folder))

            self.assertFalse(visible.exists())
            self.assertTrue((folder / "album.zip").exists())
            self.assertTrue(hidden.exists())
            self.assertFalse((folder / ".stfolder.zip").exists())

    def test_zip_single_folder_mode_archives_target_folder_itself(self):
        from archivetools import convertfolderstozips

        with tempfile.TemporaryDirectory() as temporary:
            outer = Path(temporary)
            source = outer / "album"
            source.mkdir()
            (source / "photo.jpg").write_bytes(b"photo")
            args = SimpleNamespace(aes256=None, verbose=False, single=True)
            with mock.patch("archivetools.RunSummary.emit_lines"):
                convertfolderstozips.zip_and_verify(args, str(source))
            archive = outer / "album.zip"
            self.assertFalse(source.exists())
            self.assertTrue(archive.exists())
            with zipfile.ZipFile(archive) as zipped:
                self.assertEqual(["photo.jpg"], zipped.namelist())

    def test_unzip_folder_mode_still_removes_verified_archive(self):
        from archivetools import convertzipstofolders

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            archive = folder / "bundle.zip"
            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr("inside.txt", b"inside")
            args = SimpleNamespace(aes256=None, verbose=False)
            with mock.patch("archivetools.RunSummary.emit_lines"):
                convertzipstofolders.unzip_and_verify(args, "folder", str(folder))
            self.assertFalse(archive.exists())
            self.assertEqual(b"inside", (folder / "bundle" / "inside.txt").read_bytes())


if __name__ == "__main__":
    unittest.main()
