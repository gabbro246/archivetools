import tempfile
import unittest
from pathlib import Path
from unittest import mock

from archivetools import RunSummary, cleanup


APPLEDOUBLE_CONTENT = cleanup.APPLEDOUBLE_MAGIC + b'\x00\x02\x00\x00' + (b'\x00' * 18)


class CleanupTests(unittest.TestCase):
    def test_recursive_cleanup_removes_hidden_appledouble_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            nested = root / 'album'
            nested.mkdir()
            metadata = nested / '._photo.jpg'
            metadata.write_bytes(APPLEDOUBLE_CONTENT)

            cleanup.cleanup_files(str(root))

            self.assertFalse(metadata.exists())
            self.assertFalse(nested.exists())

    def test_recursive_cleanup_keeps_normal_file_with_appledouble_name(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            user_file = root / '._something.txt'
            user_file.write_text('user-created content')

            cleanup.cleanup_files(str(root))

            self.assertEqual('user-created content', user_file.read_text())

    def test_file_cleanup_checks_appledouble_signature(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            metadata = root / '._photo.jpg'
            user_file = root / '._notes.txt'
            metadata.write_bytes(APPLEDOUBLE_CONTENT)
            user_file.write_text('notes')

            cleanup.cleanup_file(str(metadata))
            cleanup.cleanup_file(str(user_file))

            self.assertFalse(metadata.exists())
            self.assertTrue(user_file.exists())

    def test_dry_run_preserves_files_and_previews_empty_folders(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            nested = root / 'album'
            nested.mkdir()
            metadata = nested / '._photo.jpg'
            metadata.write_bytes(APPLEDOUBLE_CONTENT)
            summary = RunSummary()

            cleanup.cleanup_files(str(root), summary=summary, dry_run=True)

            self.assertTrue(metadata.exists())
            self.assertTrue(nested.exists())
            self.assertEqual(1, summary['files_removed'])
            self.assertEqual(1, summary['junk_files_removed'])
            self.assertEqual(1, summary['folders_removed'])
            self.assertEqual(1, summary['empty_folders_removed'])

    def test_cli_dry_run_passes_option_to_folder_cleanup(self):
        with tempfile.TemporaryDirectory() as temporary:
            with (
                mock.patch.object(
                    cleanup.argparse.ArgumentParser,
                    'parse_args',
                    return_value=cleanup.argparse.Namespace(
                        target=temporary, dry_run=True, verbose=False
                    ),
                ),
                mock.patch.object(cleanup, 'cleanup_files') as cleanup_files,
                mock.patch('archivetools.RunSummary.emit_lines'),
            ):
                cleanup.main()

            self.assertTrue(cleanup_files.call_args.kwargs['dry_run'])

    def test_failed_junk_folder_removal_is_counted_as_an_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            junk_folder = root / '__MACOSX'
            junk_folder.mkdir()
            (junk_folder / 'metadata').write_text('data')
            summary = RunSummary()

            with mock.patch.object(
                cleanup.shutil, 'rmtree', side_effect=OSError('not removable')
            ):
                cleanup.cleanup_files(str(root), summary=summary)

            self.assertTrue(junk_folder.exists())
            self.assertEqual(1, summary['errors'])
            self.assertEqual(0, summary['folders_removed'] or 0)


if __name__ == '__main__':
    unittest.main()
