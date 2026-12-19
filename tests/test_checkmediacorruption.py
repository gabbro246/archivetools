import subprocess
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

from archivetools import MEDIA_EXTENSIONS, RunSummary
from archivetools import checkmediacorruption as checker


class MediaValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp_dir.name)
        timer = mock.patch.object(checker.time, "monotonic", return_value=0)
        timer.start()
        self.addCleanup(timer.stop)

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_file(self, name, content=b"test"):
        path = self.folder / name
        path.write_bytes(content)
        return str(path)

    def test_image_is_verified_reopened_and_loaded(self):
        path = self.make_file("photo.jpg")
        verify_image = mock.MagicMock()
        load_image = mock.MagicMock()
        load_image.n_frames = 3
        verify_context = mock.MagicMock()
        load_context = mock.MagicMock()
        verify_context.__enter__.return_value = verify_image
        load_context.__enter__.return_value = load_image

        with mock.patch.object(
            checker.Image,
            "open",
            side_effect=[verify_context, load_context],
        ) as image_open:
            status, message = checker.check_image_file(path)

        self.assertEqual(checker.ValidationStatus.OK, status)
        self.assertEqual("", message)
        self.assertEqual(2, image_open.call_count)
        verify_image.verify.assert_called_once_with()
        self.assertEqual(3, load_image.load.call_count)
        self.assertEqual([mock.call(0), mock.call(1), mock.call(2)], load_image.seek.call_args_list)

    def test_image_decode_failure_is_corrupt(self):
        path = self.make_file("photo.jpg")
        image = mock.MagicMock()
        context = mock.MagicMock()
        context.__enter__.return_value = image
        image.verify.side_effect = OSError("broken image data")

        with mock.patch.object(checker.Image, "open", return_value=context):
            status, message = checker.check_image_file(path)

        self.assertEqual(checker.ValidationStatus.CORRUPT, status)
        self.assertIn("broken image data", message)

    def test_large_image_warning_is_suppressed(self):
        path = self.make_file("large-scan.jpg")
        image = mock.MagicMock()
        image.n_frames = 1
        context = mock.MagicMock()
        context.__enter__.return_value = image

        def open_with_warning(_path):
            warnings.warn(
                "image exceeds Pillow's advisory pixel limit",
                checker.Image.DecompressionBombWarning,
            )
            return context

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            with mock.patch.object(
                checker.Image,
                "open",
                side_effect=open_with_warning,
            ):
                status, message = checker.check_image_file(path)

        self.assertEqual(checker.ValidationStatus.OK, status)
        self.assertEqual("", message)
        self.assertFalse(
            any(
                issubclass(warning.category, checker.Image.DecompressionBombWarning)
                for warning in caught
            )
        )

    def test_decompression_bomb_error_remains_an_error(self):
        path = self.make_file("too-large.jpg")

        with mock.patch.object(
            checker.Image,
            "open",
            side_effect=checker.Image.DecompressionBombError("image is too large"),
        ):
            status, message = checker.check_image_file(path)

        self.assertEqual(checker.ValidationStatus.ERROR, status)
        self.assertIn("image is too large", message)

    def test_recoverable_truncated_jpeg_is_readable_damaged(self):
        path = self.make_file("photo.jpg")
        verify_image = mock.MagicMock()
        strict_image = mock.MagicMock()
        strict_image.n_frames = 1
        strict_image.load.side_effect = OSError(
            "image file is truncated (4 bytes not processed)"
        )
        tolerant_image = mock.MagicMock()
        tolerant_image.n_frames = 1

        contexts = []
        for image in (verify_image, strict_image, tolerant_image):
            context = mock.MagicMock()
            context.__enter__.return_value = image
            contexts.append(context)

        completed = subprocess.CompletedProcess([], 0, "0, 0, 0, 1, 384, hash\n", "")
        original_setting = checker.ImageFile.LOAD_TRUNCATED_IMAGES
        with mock.patch.object(checker.Image, "open", side_effect=contexts):
            with mock.patch.object(
                checker.subprocess,
                "run",
                return_value=completed,
            ) as run:
                status, message = checker.check_image_file(path)

        self.assertEqual(checker.ValidationStatus.READABLE_DAMAGED, status)
        self.assertIn("4 bytes not processed", message)
        tolerant_image.load.assert_called_once_with()
        self.assertEqual(original_setting, checker.ImageFile.LOAD_TRUNCATED_IMAGES)
        command = run.call_args.args[0]
        self.assertEqual("ffmpeg", command[0])
        self.assertNotIn("-xerror", command)
        self.assertEqual("1", command[command.index("-frames:v") + 1])

    def test_ffmpeg_must_produce_a_decoded_frame(self):
        path = self.make_file("photo.jpg")
        completed = subprocess.CompletedProcess([], 0, "# framemd5 header only\n", "")

        with mock.patch.object(checker.subprocess, "run", return_value=completed):
            decoded, message = checker._ffmpeg_decodes_still_image(path)

        self.assertFalse(decoded)
        self.assertIn("without producing a decoded frame", message)


    def test_truncation_fallback_is_jpeg_only(self):
        path = self.make_file("photo.png")
        with mock.patch.object(checker, "_verify_image"):
            with mock.patch.object(
                checker,
                "_decode_all_image_frames",
                side_effect=OSError("image file is truncated (4 bytes not processed)"),
            ):
                with mock.patch.object(checker, "_check_readable_damaged_jpeg") as fallback:
                    status, _ = checker.check_image_file(path)

        self.assertEqual(checker.ValidationStatus.CORRUPT, status)
        fallback.assert_not_called()

    def test_failed_tolerant_decode_remains_corrupt(self):
        path = self.make_file("photo.jpg")
        with mock.patch.object(checker, "_verify_image"):
            with mock.patch.object(
                checker,
                "_decode_all_image_frames",
                side_effect=[
                    OSError("image file is truncated (4 bytes not processed)"),
                    OSError("could not produce complete pixels"),
                ],
            ):
                with mock.patch.object(checker, "_ffmpeg_decodes_still_image") as ffmpeg:
                    status, message = checker.check_image_file(path)

        self.assertEqual(checker.ValidationStatus.CORRUPT, status)
        self.assertIn("tolerant JPEG decode also failed", message)
        ffmpeg.assert_not_called()

    def test_failed_independent_decode_remains_corrupt(self):
        path = self.make_file("photo.jpg")
        with mock.patch.object(checker, "_verify_image"):
            with mock.patch.object(
                checker,
                "_decode_all_image_frames",
                side_effect=[
                    OSError("image file is truncated (4 bytes not processed)"),
                    None,
                ],
            ):
                with mock.patch.object(
                    checker,
                    "_ffmpeg_decodes_still_image",
                    return_value=(False, "decode failed"),
                ):
                    status, message = checker.check_image_file(path)

        self.assertEqual(checker.ValidationStatus.CORRUPT, status)
        self.assertIn("independent FFmpeg decode failed", message)

    def test_missing_independent_decoder_is_error(self):
        path = self.make_file("photo.jpg")
        with mock.patch.object(checker, "_verify_image"):
            with mock.patch.object(
                checker,
                "_decode_all_image_frames",
                side_effect=[
                    OSError("image file is truncated (4 bytes not processed)"),
                    None,
                ],
            ):
                with mock.patch.object(
                    checker,
                    "_ffmpeg_decodes_still_image",
                    return_value=(None, "ffmpeg missing"),
                ):
                    status, message = checker.check_image_file(path)

        self.assertEqual(checker.ValidationStatus.ERROR, status)
        self.assertIn("could not independently confirm", message)


    def test_raw_validator_forces_postprocessing(self):
        path = self.make_file("photo.nef")
        raw_image = mock.MagicMock()
        raw_context = mock.MagicMock()
        raw_context.__enter__.return_value = raw_image
        fake_rawpy = mock.MagicMock()
        fake_rawpy.imread.return_value = raw_context

        with mock.patch.object(checker, "rawpy", fake_rawpy):
            status, message = checker.check_raw_file(path)

        self.assertEqual(checker.ValidationStatus.OK, status)
        self.assertEqual("", message)
        fake_rawpy.imread.assert_called_once_with(path)
        raw_image.postprocess.assert_called_once_with()

    def test_missing_raw_decoder_is_unsupported(self):
        path = self.make_file("photo.cr2")
        with mock.patch.object(checker, "rawpy", None):
            status, message = checker.check_raw_file(path)

        self.assertEqual(checker.ValidationStatus.UNSUPPORTED, status)
        self.assertIn("rawpy", message)

    def test_video_uses_full_ffmpeg_decode(self):
        path = self.make_file("clip.mp4")
        completed = subprocess.CompletedProcess([], 0, "", "")

        with mock.patch.object(checker.subprocess, "run", return_value=completed) as run:
            status, message = checker.check_video_file(path)

        self.assertEqual(checker.ValidationStatus.OK, status)
        self.assertEqual("", message)
        command = run.call_args.args[0]
        self.assertEqual("ffmpeg", command[0])
        self.assertNotIn("ffprobe", command)
        self.assertIn("-xerror", command)
        self.assertEqual(["0:v"], [command[command.index("-map") + 1]])
        self.assertEqual("null", command[command.index("-f") + 1])
        self.assertNotIn("timeout", run.call_args.kwargs)

    def test_ffmpeg_decode_failure_is_corrupt(self):
        path = self.make_file("clip.mp4")
        completed = subprocess.CompletedProcess([], 1, "", "invalid data found")

        with mock.patch.object(checker.subprocess, "run", return_value=completed):
            status, message = checker.check_video_file(path)

        self.assertEqual(checker.ValidationStatus.CORRUPT, status)
        self.assertIn("invalid data", message)

    def test_missing_ffmpeg_decoder_is_unsupported(self):
        path = self.make_file("clip.mp4")
        completed = subprocess.CompletedProcess(
            [],
            1,
            "",
            "Decoder (codec h264) not found for input stream #0:0",
        )

        with mock.patch.object(checker.subprocess, "run", return_value=completed):
            status, _ = checker.check_video_file(path)

        self.assertEqual(checker.ValidationStatus.UNSUPPORTED, status)

    def test_gpx_and_kml_are_fully_parsed(self):
        valid_gpx = self.make_file(
            "track.gpx",
            b'<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk /></gpx>',
        )
        malformed_kml = self.make_file(
            "map.kml",
            b'<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
        )

        self.assertEqual(
            checker.ValidationStatus.OK,
            checker.validate_media_file(valid_gpx)[0],
        )
        self.assertEqual(
            checker.ValidationStatus.CORRUPT,
            checker.validate_media_file(malformed_kml)[0],
        )

    def test_kmz_checks_archive_and_embedded_kml(self):
        valid_kmz = self.folder / "valid.kmz"
        with zipfile.ZipFile(valid_kmz, "w") as archive:
            archive.writestr(
                "doc.kml",
                '<kml xmlns="http://www.opengis.net/kml/2.2"><Document /></kml>',
            )
            archive.writestr("image.bin", b"content")

        invalid_kmz = self.folder / "invalid.kmz"
        with zipfile.ZipFile(invalid_kmz, "w") as archive:
            archive.writestr("doc.kml", "<kml><Document>")

        self.assertEqual(
            checker.ValidationStatus.OK,
            checker.validate_media_file(str(valid_kmz))[0],
        )
        self.assertEqual(
            checker.ValidationStatus.CORRUPT,
            checker.validate_media_file(str(invalid_kmz))[0],
        )

    def test_unreliable_formats_are_explicitly_unsupported(self):
        for extension in checker.UNSUPPORTED_IMAGE_EXTENSIONS:
            status, message = checker.validate_media_file(f"design{extension}")
            self.assertEqual(checker.ValidationStatus.UNSUPPORTED, status)
            self.assertIn(extension, message)

    def test_scan_logs_one_aggregate_result_per_folder(self):
        for name in ("good.jpg", "recoverable.jpg", "bad.mp4", "design.psd", "track.gpx"):
            self.make_file(name)
        self.make_file("ignored.txt")
        results = {
            "good.jpg": (checker.ValidationStatus.OK, ""),
            "recoverable.jpg": (checker.ValidationStatus.READABLE_DAMAGED, "truncated"),
            "bad.mp4": (checker.ValidationStatus.CORRUPT, "bad frames"),
            "design.psd": (checker.ValidationStatus.UNSUPPORTED, "no decoder"),
            "track.gpx": (checker.ValidationStatus.ERROR, "permission denied"),
            "ignored.txt": (
                checker.ValidationStatus.UNSUPPORTED,
                "not a recognized media extension",
            ),
        }
        summary = RunSummary()

        def validate(path):
            return results[Path(path).name]

        with mock.patch.object(
            checker,
            "validate_media_file",
            side_effect=validate,
        ) as validator:
            with mock.patch.object(checker.logging, "log") as folder_log:
                checker.check_media_files(str(self.folder), summary=summary)

        validator.assert_any_call(str(self.folder / "ignored.txt"))
        folder_log.assert_called_once()
        level, message = folder_log.call_args.args
        self.assertEqual(checker.logging.ERROR, level)
        self.assertEqual(
            "6 checked in 00:00:00 — 1 passed, 1 readable damaged, "
            "2 failed (1 corrupt, 1 error), 2 skipped.",
            message,
        )
        self.assertEqual(
            {
                "target": ".",
                "details": [
                    (checker.logging.WARNING, "SKIPPED: .psd, .txt"),
                    (checker.logging.WARNING, "DAMAGED: recoverable.jpg"),
                    (checker.logging.ERROR, "CORRUPT: bad.mp4"),
                    (checker.logging.ERROR, "ERROR: track.gpx"),
                ],
            },
            folder_log.call_args.kwargs["extra"],
        )
        self.assertEqual(6, summary["scanned"])
        self.assertEqual(1, summary["ok"])
        self.assertEqual(1, summary["readable_damaged"])
        self.assertEqual(1, summary["corrupt"])
        self.assertEqual(2, summary["unsupported"])
        self.assertEqual(1, summary["error"])

    def test_unsupported_file_uses_same_reporting_as_folder_mode(self):
        unsupported = self.make_file("notes.txt")

        with mock.patch.object(checker.logging, "log") as file_log:
            file_summary = checker.check_media_files(str(unsupported))
        with mock.patch.object(checker.logging, "log") as folder_log:
            folder_summary = checker.check_media_files(str(self.folder))

        self.assertEqual(file_log.call_args.args, folder_log.call_args.args)
        self.assertEqual(
            file_log.call_args.kwargs["extra"]["details"],
            folder_log.call_args.kwargs["extra"]["details"],
        )
        self.assertEqual(1, file_summary["unsupported"])
        self.assertEqual(1, folder_summary["unsupported"])

    def test_clean_folder_logs_only_all_ok(self):
        nested = self.folder / "album" / "day"
        nested.mkdir(parents=True)
        (nested / "photo.jpg").write_bytes(b"test")

        with mock.patch.object(
            checker,
            "validate_media_file",
            return_value=(checker.ValidationStatus.OK, ""),
        ):
            with mock.patch.object(checker.logging, "log") as folder_log:
                checker.check_media_files(str(self.folder))

        folder_log.assert_called_once_with(
            checker.logging.INFO,
            "1 checked in 00:00:00 — all OK.",
            extra={"target": str(Path("album") / "day")},
        )

    def test_move_quarantines_damaged_and_corrupt_files(self):
        for name in ("good.jpg", "recoverable.jpg", "bad.mp4", "failed.gpx"):
            self.make_file(name)
        results = {
            "good.jpg": (checker.ValidationStatus.OK, ""),
            "recoverable.jpg": (checker.ValidationStatus.READABLE_DAMAGED, "truncated"),
            "bad.mp4": (checker.ValidationStatus.CORRUPT, "bad frames"),
            "failed.gpx": (checker.ValidationStatus.ERROR, "permission denied"),
        }
        summary = RunSummary()

        with mock.patch.object(
            checker,
            "validate_media_file",
            side_effect=lambda path: results[Path(path).name],
        ):
            with mock.patch.object(checker.logging, "log") as folder_log:
                checker.check_media_files(str(self.folder), summary=summary, move=True)

        self.assertTrue((self.folder / "DAMAGED" / "recoverable.jpg").is_file())
        self.assertTrue((self.folder / "CORRUPT" / "bad.mp4").is_file())
        self.assertTrue((self.folder / "good.jpg").is_file())
        self.assertTrue((self.folder / "failed.gpx").is_file())
        self.assertFalse((self.folder / "recoverable.jpg").exists())
        self.assertFalse((self.folder / "bad.mp4").exists())
        self.assertEqual(2, summary["moved"])
        self.assertEqual(0, summary["move_errors"] or 0)
        self.assertEqual(
            [
                (checker.logging.WARNING, "DAMAGED: recoverable.jpg moved to DAMAGED/"),
                (checker.logging.ERROR, "CORRUPT: bad.mp4 moved to CORRUPT/"),
                (checker.logging.ERROR, "ERROR: failed.gpx"),
            ],
            folder_log.call_args.kwargs["extra"]["details"],
        )

    def test_move_renames_conflicts_without_overwriting(self):
        corrupt_folder = self.folder / "CORRUPT"
        corrupt_folder.mkdir()
        (corrupt_folder / "bad.jpg").write_bytes(b"existing")
        self.make_file("bad.jpg", b"new")

        with mock.patch.object(
            checker,
            "validate_media_file",
            return_value=(checker.ValidationStatus.CORRUPT, "broken"),
        ):
            with mock.patch.object(checker.logging, "log") as folder_log:
                checker.check_media_files(str(self.folder), move=True)

        self.assertEqual(b"existing", (corrupt_folder / "bad.jpg").read_bytes())
        self.assertEqual(b"new", (corrupt_folder / "bad_1.jpg").read_bytes())
        details = [
            detail
            for call in folder_log.call_args_list
            for detail in call.kwargs["extra"]["details"]
        ]
        self.assertIn(
            (checker.logging.ERROR, "CORRUPT: bad.jpg moved to CORRUPT/bad_1.jpg"),
            details,
        )
        self.assertFalse((corrupt_folder / "CORRUPT").exists())

    def test_move_reports_existing_quarantine_files_and_moves_new_files(self):
        for folder_name in ("CORRUPT", "DAMAGED"):
            quarantine = self.folder / folder_name
            quarantine.mkdir()
            (quarantine / "old.jpg").write_bytes(b"old")
        self.make_file("new-bad.jpg")
        summary = RunSummary()

        def validate(path):
            if Path(path).parent.name == "DAMAGED":
                return checker.ValidationStatus.READABLE_DAMAGED, "damaged"
            return checker.ValidationStatus.CORRUPT, "broken"

        with mock.patch.object(
            checker,
            "validate_media_file",
            side_effect=validate,
        ) as validator:
            with mock.patch.object(checker.logging, "log") as folder_log:
                checker.check_media_files(str(self.folder), summary=summary, move=True)

        self.assertEqual(
            {
                str(self.folder / "new-bad.jpg"),
                str(self.folder / "CORRUPT" / "old.jpg"),
                str(self.folder / "DAMAGED" / "old.jpg"),
            },
            {call.args[0] for call in validator.call_args_list},
        )
        self.assertTrue((self.folder / "CORRUPT" / "new-bad.jpg").is_file())
        self.assertEqual(b"old", (self.folder / "CORRUPT" / "old.jpg").read_bytes())
        self.assertEqual(b"old", (self.folder / "DAMAGED" / "old.jpg").read_bytes())
        self.assertFalse((self.folder / "CORRUPT" / "CORRUPT").exists())
        self.assertFalse((self.folder / "DAMAGED" / "CORRUPT").exists())
        self.assertEqual(3, summary["scanned"])
        self.assertEqual(1, summary["moved"])
        details = [
            detail
            for call in folder_log.call_args_list
            for detail in call.kwargs["extra"]["details"]
        ]
        self.assertIn((checker.logging.ERROR, "CORRUPT: old.jpg"), details)
        self.assertIn((checker.logging.WARNING, "DAMAGED: old.jpg"), details)

    def test_move_does_not_nest_when_quarantine_folder_is_the_target(self):
        corrupt_folder = self.folder / "CORRUPT"
        corrupt_folder.mkdir()
        old_file = corrupt_folder / "old.jpg"
        old_file.write_bytes(b"old")

        with mock.patch.object(
            checker,
            "validate_media_file",
            return_value=(checker.ValidationStatus.CORRUPT, "broken"),
        ) as validator:
            with mock.patch.object(checker.logging, "log") as folder_log:
                checker.check_media_files(str(corrupt_folder), move=True)

        validator.assert_called_once_with(str(old_file))
        self.assertIn(
            (checker.logging.ERROR, "CORRUPT: old.jpg"),
            folder_log.call_args.kwargs["extra"]["details"],
        )
        self.assertEqual(b"old", old_file.read_bytes())
        self.assertFalse((corrupt_folder / "CORRUPT").exists())

    def test_every_media_extension_has_an_explicit_route(self):
        routed = (
            checker.PILLOW_IMAGE_EXTENSIONS
            | checker.HEIF_EXTENSIONS
            | checker.RAW_EXTENSIONS
            | checker.UNSUPPORTED_IMAGE_EXTENSIONS
            | set(checker.VIDEO_EXTENSIONS)
            | {".gpx", ".kml", ".kmz"}
        )
        self.assertEqual(set(MEDIA_EXTENSIONS), routed)


if __name__ == "__main__":
    unittest.main()
