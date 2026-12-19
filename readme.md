# ArchiveTools

ArchiveTools is a suite of Python-based tools for streamlining file management tasks. It includes utilities for converting folders to ZIP archives (optionally with AES-256 encryption), extracting ZIPs with password handling, organizing media by date, detecting and deleting duplicate files, flattening folder structures, cleaning up junk and empty files/folders, and setting file creation and modification dates using EXIF data, sidecar files, or metadata. The tools are designed to simplify managing large file collections and maintaining organized directories.

## Usage

* For installation see: [Installation](docs/installation.md)
* For more details about flags see: [Flags](docs/flags.md)

Commands that reject a selected file report: `Selected file is not supported by this command.` The corruption checker includes unsupported files in its normal grouped results in both target modes.

### Organize all Media by Date

This script organizes either one media file or every media file directly inside a folder into dated subfolders. The date can come from EXIF data, sidecars, filenames, metadata, or folder names. Matching sidecars move with the media file. Optionally, early morning times can be treated as belonging to the previous day (`--midnight-shift`).

```bash
organizebydate TARGET --[day|week|month|year] [--rename] [--mode mode] [--midnight-shift] [--verbose]
```

### Flatten Folder Structure

For a folder target, this script moves files from its subfolders into that folder and removes emptied subfolders. For a file target, it moves only that file one directory level upward and removes its source folder if it becomes empty. `--depth` applies only to folder targets. Conflicting files can be renamed instead of skipped.

```bash
flattenfolder TARGET [--rename] [--depth n] [--verbose]
```

### Convert all Folders to ZIPs

This command accepts folders only. By default, it compresses each immediate subfolder into an individual ZIP and ignores hidden subfolders whose names start with `.`. Add `-s/--single` to compress the target folder itself into a sibling ZIP instead. Verified source folders are removed in both modes. A file target is rejected with an error. AES-256 encryption is optional.

```bash
convertfolderstozips TARGET [-s|--single] [--aes256 [password]] [--verbose]
```

If no password is specified with `--aes256`, you will be prompted securely.

### Convert all ZIPs to Folders

For a folder target, this script extracts every ZIP directly inside it. For a ZIP file target, it extracts only that archive into a sibling folder. Verified source archives are removed in both modes. Any other file type is rejected with an error. AES-256 password handling is supported.

```bash
convertzipstofolders TARGET [--aes256 [password]] [--verbose]
```

If no password is specified with `--aes256`, you will be prompted securely when needed.

### Delete all Duplicate Files

For a folder target, this script recursively finds duplicate media and keeps one preferred copy from each matching group. For a file target, it processes only the matching group that contains the selected file, but removes every non-preferred copy in that group. The preferred copy is chosen using the selected date strategy, with a deterministic path-based tie-break when dates match. Dry runs always list every planned deletion and the copy that would be kept.

```bash
deleteduplicates TARGET [--mode mode] [--dry-run] [--verbose]
```

### Set Files to Selected Date

This script updates either one media file or every media file directly inside a folder. The date can be chosen from EXIF data, ffprobe metadata, sidecars, filenames, folder names, or file timestamps. It also updates matching sidecars, JPEG EXIF metadata, and MP4/MOV metadata where possible.

Supports dry-run mode and force-overwrite mode.

```bash
setdates TARGET [--mode mode] [--force] [--dry-run] [--verbose]
```

### Clean up Junk Files and Empty Folders

For a file target, this script removes that file only if it is junk or an empty sidecar, then removes only parent directories made empty by that removal. For a folder target, it recursively removes junk files/folders, empty sidecars, and empty folders. Files whose names start with `._` are removed only when their contents identify them as AppleDouble metadata. Use `--dry-run` to preview every removal without changing anything.

```bash
cleanup TARGET [--dry-run] [--verbose]
```

### Check Media Files for Corruption

This script checks exactly one file when given a file target, or recursively checks every file under a folder target. Recognized images and RAW photos are fully decoded, videos are decoded from beginning to end with FFmpeg, and GPX/KML/KMZ files are parsed. Files outside the recognized media extension list are reported as `UNSUPPORTED`. Each file is classified as `OK`, `READABLE_DAMAGED`, `CORRUPT`, `UNSUPPORTED`, or `ERROR`; only files that complete strict format-specific validation count as OK. JPEGs with an allowlisted truncation error are reported as readable but damaged only when complete tolerant Pillow decoding and an independent FFmpeg frame decode both succeed. Every frame of multi-frame images is checked.

FFmpeg must be installed and available on `PATH` for video validation. One grouped result, including elapsed time, is logged per folder containing files. By default and with `--logs`, skipped extensions and each readable-damaged, corrupt, or error file are shown as color-coded tree entries below the folder result. Folders where everything passes simply report that all files are OK. Use `--move` to move readable-damaged files into a `DAMAGED` subfolder and corrupt files into a `CORRUPT` subfolder beside the originals. Existing files are never overwritten.

```bash
checkmediacorruption TARGET [--move] [--logs | --split-logs | --all-logs] [--verbose]
```

Logging to files is off by default; console results are always shown. Choose one logging option:

| Flag | Files saved |
| --- | --- |
| `--logs` | One log matching the console results, including folder details and the final summary. |
| `--split-logs` | A simplified main log with folder progress and the final summary, plus `CORRUPT`, `DAMAGED`, and `ERROR` files. |
| `--all-logs` | The same simplified main log and category files, plus `SKIPPED` and `OK` files. |

Logs are saved in the directory where you run the command, named `archivetools_checkmediacorruption_FOLDER_YYYYMMDDHHMMSS.log` using the scan's start time. `FOLDER` is the checked folder's name (or the parent folder for a file target). A numbered suffix prevents overwriting logs from scans started in the same second. The main log starts with the full target path. Logs update after each folder finishes; the current scan's log files are excluded from checking.

Category files add a suffix such as `_CORRUPT.log` and list the original absolute paths, one per line. Each ends with a summary when the scan completes, such as `SUMMARY: 2 corrupt files.` or `SUMMARY: No corrupt files.` With `--move`, these paths still refer to the files' locations before moving. With `--split-logs` or `--all-logs`, the console matches the simplified main log: folder progress and summaries, without individual file details or skipped-extension lists, even with `--verbose`.

---

© 2025 gabbro246. All rights reserved.
