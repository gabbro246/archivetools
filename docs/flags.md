## ArchiveTools Flags Overview

| Flag               | Description                                                                                                                                      | Required | Scripts                                                   |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------ | -------- | --------------------------------------------------------- |
| `-v`, `--version`  | Display script version.                                                                                                                          |          | All                                                       |
| `TARGET`           | Positional path to an existing file or folder. Accepted target types depend on the command, as listed below.                                     | yes      | All                                                       |
| `--mode`           | Mode for date selection. One of `default`, `oldest`, `newest`, `exif`, `ffprobe`, `sidecar`, `filename`, `folder`, `metadata`.                   |          | `organizebydate.py`, `setdates.py`, `deleteduplicates.py` |
| `--rename`         | Rename files instead of skipping them if duplicates exist or conflicts occur.                                                                    |          | `organizebydate.py`, `flattenfolder.py`                   |
| `-s`, `--single`   | Archive the target folder itself instead of each immediate subfolder.                                                                             |          | `convertfolderstozips.py`                                 |
| `--depth`          | Specifies folder flattening depth. Ignored for a file target.                                                                                    |          | `flattenfolder.py`                                        |
| `-d`, `--day`      | Organize by day (e.g., `YYYYMMDD`).                                                                                                              | yes\*    | `organizebydate.py`                                       |
| `-w`, `--week`     | Organize by ISO week (e.g., `YYYYMMDD-YYYYMMDD - KWww`).                                                                                         | yes\*    | `organizebydate.py`                                       |
| `-m`, `--month`    | Organize by month (e.g., `YYYYMMDD-YYYYMMDD - Februar`).                                                                                         | yes\*    | `organizebydate.py`                                       |
| `-y`, `--year`     | Organize by year (e.g., `YYYY`).                                                                                                                 | yes\*    | `organizebydate.py`                                       |
| `--force`          | Force overwrite of all timestamps, even if they already exist.                                                                                   |          | `setdates.py`                                             |
| `--move`           | Move readable-damaged and corrupt files into `DAMAGED` and `CORRUPT` subfolders without overwriting existing files.                              |          | `checkmediacorruption.py`                                 |
| `--logs`          | Save media check console results and summary in one log file. | | `checkmediacorruption.py` |
| `--split-logs`    | Save a simplified main log plus CORRUPT, DAMAGED, and ERROR path lists. | | `checkmediacorruption.py` |
| `--all-logs`      | Save a simplified main log plus CORRUPT, DAMAGED, ERROR, SKIPPED, and OK path lists. | | `checkmediacorruption.py` |
| `--dry-run`        | Preview changes without modifying files or metadata.                                                                                             |          | `cleanup.py`, `setdates.py`, `deleteduplicates.py`        |
| `--midnight-shift` | Treat early morning times (e.g., 00:00–03:00) as belonging to the previous day. Optional value in hours. Defaults to 3h if used without a value. |          | `organizebydate.py`                                       |
| `--aes256`         | Enable AES-256 encryption or decryption. Optionally supply a password directly. If omitted, you will be prompted.                                |          | `convertfolderstozips.py`, `convertzipstofolders.py`      |
| `--verbose`        | Enable verbose output with detailed logs for each processing step.                                                                               |          | All                                                       |


### Target Behavior

Commands that reject a selected file report: `Selected file is not supported by this command.` The corruption checker reports unsupported files in its grouped results in both target modes.

| Command                     | File target                                                      | Folder target                                                   |
| --------------------------- | ---------------------------------------------------------------- | --------------------------------------------------------------- |
| `organizebydate`            | Organizes only that media file.                                  | Organizes media files directly inside the folder.               |
| `flattenfolder`             | Moves only that file one level up and removes its source folder if empty. | Moves files from subfolders into the target folder.             |
| `convertfolderstozips`      | Not accepted; the command exits with an error.                   | Converts non-hidden immediate subfolders by default; `--single` converts the target folder itself. Verified source folders are removed. |
| `convertzipstofolders`      | Extracts a `.zip` file and removes it after verification. Other file types cause an error. | Extracts immediate ZIPs and removes verified archives.          |
| `deleteduplicates`          | Processes the selected file's full duplicate group.              | Recursively removes duplicate groups from the folder tree.      |
| `setdates`                  | Updates only that supported media file and its sidecars.         | Updates supported media files directly inside the folder.       |
| `cleanup`                   | Checks that file and removes parent folders made empty by its removal. | Recursively cleans files and folders.                            |
| `checkmediacorruption`      | Validates only that file.                                        | Recursively validates all files.                                |

### `--mode` Options

| Mode       | Description                                                         |
| ---------- | ------------------------------------------------------------------- |
| `default`  | Heuristic: FFprobe > EXIF > Filename > Folder > Sidecar > Metadata. |
| `oldest`   | Selects the oldest date from any source.                            |
| `newest`   | Selects the newest date from any source.                            |
| `exif`     | Uses EXIF dates only, fallback to `default`.                        |
| `ffprobe`  | Uses FFprobe metadata from video files, fallback to `default`.      |
| `sidecar`  | Uses sidecar file dates, fallback to `default`.                     |
| `filename` | Extracts date from filename, fallback to `default`.                 |
| `folder`   | Extracts date from parent folder name, fallback to `default`.       |
| `metadata` | Uses file timestamps (Created, Modified), fallback to `default`.    |
