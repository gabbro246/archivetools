## 3.3.1

- Logs now use aligned labels, color-coded issue trees, and clearly separated summaries.

## 3.3.0

- Slightly damaged JPEGs that remain fully readable are now reported separately instead of as corrupt.
- Multi-frame images now have every frame checked.

## 3.2.1

- Media check results are grouped by folder, with skipped extensions and each failed file on clear, indented lines.

## 3.2.0

- Media checks now fully decode supported images, RAW photos, and videos instead of relying on basic file reads.
- Results now distinguish corrupt, unsupported, and failed checks.
- Non-media files are reported as unsupported, while GPX, KML, and KMZ files are properly parsed.

## 3.1.1

- Rolled the command set back to the simpler 1.1.x folder-based workflow.
- Removed the `--single` workflow and the `converttozip` / `converttofolder` commands introduced later.
- ZIP conversion still verifies archives before removing source data.

## 2.0.0

- Added `converttozip` and `converttofolder` for more flexible ZIP conversion.
- Added dry runs, recursive batch conversion, conflict renaming, optional source retention, and verification controls to the new ZIP tools.
- Kept support for targeting either a batch or a single item across the main tools.

## 1.2.1

- Updated and reorganized the usage and command-line flag documentation.

## 1.2.0

- Added `-s/--single` to every tool so you can operate on one file or folder instead of a whole batch.
- Commands now require either `--folder` or `--single` as the target.

## 1.1.1

- Simplified the installation instructions.

## 1.1.0

- Added an end-of-run summary with counts, duration, errors, and operation-specific details.

## 1.0.2

- ZIP conversion commands now require `--folder`, reducing accidental runs without a target.
- Expanded the installation instructions for package and dependency setup.

## 1.0.1

- Fixed ZIP conversion commands so their folder, verbosity, and encryption options are applied correctly.

## 1.0.0

- ArchiveTools can now be installed as a standard Python package.
- The command-line tools are installed together as part of the package.

## 0.8.0

- No user-facing behavior changes.

## 0.7.0

- Moved installation and flag guides into a dedicated documentation folder.

## 0.6.0

- Added a media corruption checker for supported images, videos, and other media.
- Added cleanup for junk files, empty sidecars, and empty folders.
- Duplicate detection now covers all supported media types.
- Added `--verbose` to every tool for more detailed output.

## 0.5.0

- Simplified dependency installation with a `requirements.txt` file.

## 0.4.0

- ZIP creation now reports clearer errors when a file cannot be added to an archive.

## 0.3.5

- Added `.aae` sidecar support.

## 0.3.4

- Added `.nev` video support.

## 0.3.3

- Improved date detection from sidecar files, including JSON sidecars.

## 0.3.2

- Added `.gpx`, `.kml`, and `.kmz` support.
- Folder names for weeks and months can now be customized.

## 0.3.1

- Expanded and clarified the usage, flags, and installation documentation.

## 0.3.0

- Added optional AES-256 encryption for ZIP archives.
- Fixed `--midnight-shift` date handling.

## 0.2.0

- Added `--midnight-shift` so media captured shortly after midnight can be grouped with the previous day.

## 0.1.1

- Reduced noisy output when organizing files by date.

## 0.1.0

- First versioned release.
- Added `--version` to the command-line tools.
