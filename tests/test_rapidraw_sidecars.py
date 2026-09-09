import datetime
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from archivetools import SIDECAR_EXTENSIONS, cleanup, organizebydate, setdates


class RapidRawSidecarTests(unittest.TestCase):
    def test_extensions_are_registered_as_sidecars(self):
        self.assertIn(".rrdata", SIDECAR_EXTENSIONS)
        self.assertIn(".rrexif", SIDECAR_EXTENSIONS)

    def test_organize_moves_rapidraw_sidecars_with_photo(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            photo = folder / "photo.nef"
            rrdata = folder / "photo.nef.rrdata"
            rrexif = folder / "photo.nef.rrexif"
            photo.write_bytes(b"raw")
            rrdata.write_text("{}")
            rrexif.write_bytes(b"exif")
            selected_date = ("Filename", datetime.datetime(2024, 1, 2, 12, 0))

            with (
                mock.patch.object(organizebydate, "get_dates_from_file", return_value={}),
                mock.patch.object(organizebydate, "select_date", return_value=selected_date),
            ):
                organizebydate.organize_files(
                    str(photo), "default", False, 0, lambda date: "20240102"
                )

            destination = folder / "20240102"
            self.assertTrue((destination / photo.name).exists())
            self.assertTrue((destination / rrdata.name).exists())
            self.assertTrue((destination / rrexif.name).exists())

    def test_setdates_updates_double_extension_sidecars(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            photo = folder / "photo.nef"
            sidecars = [folder / "photo.nef.rrdata", folder / "photo.nef.rrexif"]
            photo.write_bytes(b"raw")
            for sidecar in sidecars:
                sidecar.write_bytes(b"sidecar")

            selected_date = datetime.datetime(2024, 1, 2, 12, 0)
            self.assertTrue(setdates.set_sidecar_timestamps(str(photo), selected_date))

            for sidecar in sidecars:
                self.assertAlmostEqual(
                    selected_date.timestamp(), os.path.getmtime(sidecar), delta=1
                )

    def test_cleanup_removes_empty_rapidraw_sidecars(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            sidecars = [folder / "photo.nef.rrdata", folder / "photo.jpg.rrexif"]
            for sidecar in sidecars:
                sidecar.write_bytes(b"")

            cleanup.cleanup_files(str(folder))

            for sidecar in sidecars:
                self.assertFalse(sidecar.exists())


if __name__ == "__main__":
    unittest.main()
