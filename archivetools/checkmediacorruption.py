import argparse
import logging
import os
import shutil
import subprocess
import threading
import time
import warnings
import xml.etree.ElementTree as ElementTree
import zipfile
from contextlib import ExitStack, contextmanager
from datetime import datetime
from enum import Enum

from PIL import Image, ImageFile, UnidentifiedImageError

from archivetools import (
    IMAGE_EXTENSIONS,
    MEDIA_EXTENSIONS,
    OTHER_EXTENSIONS,
    VIDEO_EXTENSIONS,
    ColoredFormatter,
    RunSummary,
    format_duration,
    resolve_target,
    __version__,
)

try:
    import rawpy
except ImportError:
    rawpy = None

try:
    from pillow_heif import register_heif_opener
except ImportError:
    register_heif_opener = None


class ValidationStatus(str, Enum):
    OK = "OK"
    READABLE_DAMAGED = "READABLE_DAMAGED"
    CORRUPT = "CORRUPT"
    UNSUPPORTED = "UNSUPPORTED"
    ERROR = "ERROR"


MOVE_FOLDERS = {
    ValidationStatus.READABLE_DAMAGED: "DAMAGED",
    ValidationStatus.CORRUPT: "CORRUPT",
}
MOVE_FOLDER_NAMES = frozenset(MOVE_FOLDERS.values())


RESULT_LOG_NAMES = {
    ValidationStatus.CORRUPT: "CORRUPT",
    ValidationStatus.READABLE_DAMAGED: "DAMAGED",
    ValidationStatus.UNSUPPORTED: "SKIPPED",
    ValidationStatus.ERROR: "ERROR",
    ValidationStatus.OK: "OK",
}


class ScanLogFormatter(ColoredFormatter):
    @classmethod
    def _colored_line(cls, level_name, text):
        return text


@contextmanager
def _scan_logs(target, mode=None):
    """Reserve an optional log set and close every stream even if a scan fails."""
    if mode is None:
        yield set(), {}
        return
    result_names = {
        status: name for status, name in RESULT_LOG_NAMES.items()
        if mode == "all" or (
            mode == "split"
            and status in (
                ValidationStatus.CORRUPT,
                ValidationStatus.READABLE_DAMAGED,
                ValidationStatus.ERROR,
            )
        )
    }
    folder = os.path.dirname(target) if os.path.isfile(target) else target
    folder_name = os.path.basename(folder) or "root"
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    base = os.path.join(
        os.getcwd(), f"archivetools_checkmediacorruption_{folder_name}_{timestamp}"
    )
    suffixes = [""] + list(result_names.values())
    counter = 0
    while True:
        stem = f"{base}_{counter}" if counter else base
        paths = [f"{stem}{'_' + suffix if suffix else ''}.log" for suffix in suffixes]
        streams = []
        try:
            for path in paths:
                streams.append(open(path, "x", encoding="utf-8"))
        except OSError as exc:
            for path, stream in zip(paths, streams):
                stream.close()
                os.unlink(path)
            if isinstance(exc, FileExistsError):
                counter += 1
                continue
            raise
        break

    with ExitStack() as stack:
        for stream in streams:
            stack.enter_context(stream)
        main_log = streams[0]
        main_log.write(os.path.abspath(target) + "\n\n")
        main_log.flush()
        handler = logging.StreamHandler(main_log)
        handler.setFormatter(ScanLogFormatter())
        logger = logging.getLogger()
        logger.addHandler(handler)
        stack.callback(handler.close)
        stack.callback(logger.removeHandler, handler)
        result_logs = dict(zip(result_names, streams[1:]))
        yield set(paths), result_logs


PILLOW_IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".tiff", ".tif", ".bmp", ".gif",
    ".webp", ".ico",
}
HEIF_EXTENSIONS = {".heic", ".heif"}
RAW_EXTENSIONS = {".nef", ".dng", ".raw", ".cr2", ".arw", ".orf", ".rw2"}
UNSUPPORTED_IMAGE_EXTENSIONS = {".psd", ".svg", ".eps", ".ai", ".indd"}

FFMPEG_UNSUPPORTED_MESSAGES = (
    "decoder not found",
    "no decoder found",
    "not found for input stream",
    "unknown decoder",
    "unsupported codec",
    "codec is not supported",
    "not currently supported",
    "operation not implemented",
    "function not implemented",
)


JPEG_EXTENSIONS = {".jpg", ".jpeg"}
JPEG_TRUNCATION_MESSAGES = ("image file is truncated",)
_PILLOW_TRUNCATION_LOCK = threading.RLock()

def _result(status, message=""):
    return status, message.strip()


def _check_file_access(path):
    try:
        with open(path, "rb"):
            pass
    except OSError as exc:
        return _result(ValidationStatus.ERROR, str(exc))
    return None


@contextmanager
def _pillow_truncated_images(enabled):
    """Temporarily set Pillow truncation handling and always restore it."""
    with _PILLOW_TRUNCATION_LOCK:
        previous = ImageFile.LOAD_TRUNCATED_IMAGES
        ImageFile.LOAD_TRUNCATED_IMAGES = enabled
        try:
            yield
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = previous


@contextmanager
def _open_image(path):
    """Open an image without printing Pillow's advisory large-image warning."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        with Image.open(path) as img:
            yield img


def _verify_image(path):
    with _pillow_truncated_images(False):
        with _open_image(path) as img:
            img.verify()


def _decode_all_image_frames(path, allow_truncated=False):
    with _pillow_truncated_images(allow_truncated):
        with _open_image(path) as img:
            frame_count = int(getattr(img, "n_frames", 1) or 1)
            if frame_count < 1:
                raise OSError("image contains no decodable frames")
            for frame_index in range(frame_count):
                img.seek(frame_index)
                img.load()


def _is_allowlisted_jpeg_truncation(path, error):
    if os.path.splitext(path)[1].lower() not in JPEG_EXTENSIONS:
        return False
    message = str(error).lower()
    return any(marker in message for marker in JPEG_TRUNCATION_MESSAGES)


def _ffmpeg_decodes_still_image(path):
    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-loglevel", "error",
                "-i", path,
                "-map", "0:v:0",
                "-frames:v", "1",
                "-f", "framemd5",
                "-",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except FileNotFoundError:
        return None, "ffmpeg is not installed or not on PATH"
    except OSError as exc:
        return None, str(exc)
    except Exception as exc:
        return None, str(exc)

    if result.returncode != 0:
        message = (result.stderr or "").strip() or f"ffmpeg exited with status {result.returncode}"
        return False, message

    frame_lines = [
        line for line in (result.stdout or "").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    if not frame_lines:
        return False, "ffmpeg completed without producing a decoded frame"
    return True, ""


def _check_readable_damaged_jpeg(path, strict_error):
    try:
        _decode_all_image_frames(path, allow_truncated=True)
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        return _result(
            ValidationStatus.CORRUPT,
            f"{strict_error}; tolerant JPEG decode also failed: {exc}",
        )
    except Exception as exc:
        return _result(ValidationStatus.ERROR, str(exc))

    ffmpeg_ok, ffmpeg_message = _ffmpeg_decodes_still_image(path)
    if ffmpeg_ok is None:
        return _result(
            ValidationStatus.ERROR,
            f"could not independently confirm readable JPEG: {ffmpeg_message}",
        )
    if not ffmpeg_ok:
        return _result(
            ValidationStatus.CORRUPT,
            f"{strict_error}; independent FFmpeg decode failed: {ffmpeg_message}",
        )

    return _result(
        ValidationStatus.READABLE_DAMAGED,
        f"strict decode failed but tolerant Pillow and FFmpeg decoding succeeded: {strict_error}",
    )


def check_image_file(path):
    """Strictly verify and fully decode every image frame."""
    access_error = _check_file_access(path)
    if access_error:
        return access_error

    try:
        _verify_image(path)
        _decode_all_image_frames(path)
        return _result(ValidationStatus.OK)
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        if _is_allowlisted_jpeg_truncation(path, exc):
            return _check_readable_damaged_jpeg(path, str(exc))
        return _result(ValidationStatus.CORRUPT, str(exc))
    except Exception as exc:
        return _result(ValidationStatus.ERROR, str(exc))


def check_heif_file(path):
    if register_heif_opener is None:
        return _result(
            ValidationStatus.UNSUPPORTED,
            "HEIF validation requires the pillow-heif package",
        )

    try:
        register_heif_opener()
    except Exception as exc:
        return _result(ValidationStatus.ERROR, f"could not initialize HEIF decoder: {exc}")
    return check_image_file(path)


def check_raw_file(path):
    access_error = _check_file_access(path)
    if access_error:
        return access_error
    if rawpy is None:
        return _result(
            ValidationStatus.UNSUPPORTED,
            "RAW validation requires the rawpy package",
        )

    try:
        with rawpy.imread(path) as raw:
            raw.postprocess()
        return _result(ValidationStatus.OK)
    except Exception as exc:
        exception_name = type(exc).__name__
        if exception_name == "LibRawFileUnsupportedError":
            return _result(ValidationStatus.UNSUPPORTED, str(exc))
        if isinstance(exc, (PermissionError, FileNotFoundError, MemoryError)):
            return _result(ValidationStatus.ERROR, str(exc))
        if exception_name.startswith("LibRaw") or isinstance(exc, (OSError, ValueError)):
            return _result(ValidationStatus.CORRUPT, str(exc))
        return _result(ValidationStatus.ERROR, str(exc))


def check_video_file(path):
    """Decode every video stream from beginning to end with ffmpeg."""
    access_error = _check_file_access(path)
    if access_error:
        return access_error

    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-loglevel", "error",
                "-xerror",
                "-err_detect", "explode",
                "-i", path,
                "-map", "0:v",
                "-f", "null",
                "-",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
    except FileNotFoundError:
        return _result(ValidationStatus.ERROR, "ffmpeg is not installed or not on PATH")
    except OSError as exc:
        return _result(ValidationStatus.ERROR, str(exc))
    except Exception as exc:
        return _result(ValidationStatus.ERROR, str(exc))

    if result.returncode == 0:
        return _result(ValidationStatus.OK)

    message = (result.stderr or "").strip() or f"ffmpeg exited with status {result.returncode}"
    message_lower = message.lower()
    if any(marker in message_lower for marker in FFMPEG_UNSUPPORTED_MESSAGES):
        return _result(ValidationStatus.UNSUPPORTED, message)
    return _result(ValidationStatus.CORRUPT, message)


def _xml_root_name(root):
    return root.tag.rsplit("}", 1)[-1].lower() if isinstance(root.tag, str) else ""


def _parse_xml(source, expected_root):
    tree = ElementTree.parse(source)
    root_name = _xml_root_name(tree.getroot())
    if root_name != expected_root:
        raise ValueError(f"expected <{expected_root}> root element, found <{root_name or 'unknown'}>")


def check_xml_geo_file(path, expected_root):
    access_error = _check_file_access(path)
    if access_error:
        return access_error
    try:
        _parse_xml(path, expected_root)
        return _result(ValidationStatus.OK)
    except (ElementTree.ParseError, ValueError) as exc:
        return _result(ValidationStatus.CORRUPT, str(exc))
    except OSError as exc:
        return _result(ValidationStatus.ERROR, str(exc))
    except Exception as exc:
        return _result(ValidationStatus.ERROR, str(exc))


def check_kmz_file(path):
    access_error = _check_file_access(path)
    if access_error:
        return access_error
    try:
        with zipfile.ZipFile(path) as archive:
            bad_member = archive.testzip()
            if bad_member:
                return _result(
                    ValidationStatus.CORRUPT,
                    f"CRC check failed for archived file: {bad_member}",
                )

            kml_members = [
                name for name in archive.namelist()
                if not name.endswith("/") and name.lower().endswith(".kml")
            ]
            if not kml_members:
                return _result(ValidationStatus.CORRUPT, "KMZ archive contains no KML file")

            for member in kml_members:
                with archive.open(member) as kml_file:
                    _parse_xml(kml_file, "kml")
        return _result(ValidationStatus.OK)
    except (zipfile.BadZipFile, ElementTree.ParseError, ValueError, RuntimeError) as exc:
        return _result(ValidationStatus.CORRUPT, str(exc))
    except OSError as exc:
        return _result(ValidationStatus.ERROR, str(exc))
    except Exception as exc:
        return _result(ValidationStatus.ERROR, str(exc))


def validate_media_file(path):
    ext = os.path.splitext(path)[1].lower()

    if ext in PILLOW_IMAGE_EXTENSIONS:
        return check_image_file(path)
    if ext in HEIF_EXTENSIONS:
        return check_heif_file(path)
    if ext in RAW_EXTENSIONS:
        return check_raw_file(path)
    if ext in UNSUPPORTED_IMAGE_EXTENSIONS:
        return _result(
            ValidationStatus.UNSUPPORTED,
            f"no reliable full-file validator is available for {ext}",
        )
    if ext in VIDEO_EXTENSIONS:
        return check_video_file(path)
    if ext == ".gpx":
        return check_xml_geo_file(path, "gpx")
    if ext == ".kml":
        return check_xml_geo_file(path, "kml")
    if ext == ".kmz":
        return check_kmz_file(path)
    if ext in IMAGE_EXTENSIONS or ext in OTHER_EXTENSIONS or ext in MEDIA_EXTENSIONS:
        return _result(
            ValidationStatus.UNSUPPORTED,
            f"no format-specific validator is available for {ext}",
        )
    return _result(ValidationStatus.UNSUPPORTED, "file extension is not in MEDIA_EXTENSIONS")


def _record_result(summary, status):
    summary.inc(status.value.lower())


def _is_in_move_folder(path):
    current = os.path.abspath(path)
    while True:
        if os.path.basename(current) in MOVE_FOLDER_NAMES:
            return True
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent


def _unique_move_destination(target_folder, filename):
    destination = os.path.join(target_folder, filename)
    if not os.path.lexists(destination):
        return destination

    base, extension = os.path.splitext(filename)
    counter = 1
    while True:
        destination = os.path.join(target_folder, f"{base}_{counter}{extension}")
        if not os.path.lexists(destination):
            return destination
        counter += 1


def _move_flagged_file(file_path, status):
    folder_name = MOVE_FOLDERS[status]
    target_folder = os.path.join(os.path.dirname(file_path), folder_name)
    try:
        os.makedirs(target_folder, exist_ok=True)
        destination = _unique_move_destination(
            target_folder,
            os.path.basename(file_path),
        )
        shutil.move(file_path, destination)
    except OSError as exc:
        return None, str(exc)

    return destination, ""


def _moved_file_detail(filename, destination):
    destination_folder = os.path.basename(os.path.dirname(destination))
    destination_name = os.path.basename(destination)
    if destination_name == filename:
        return f"{filename} moved to {destination_folder}/"
    return f"{filename} moved to {destination_folder}/{destination_name}"


def _log_folder_result(
    folder_path,
    counts,
    skipped_extensions,
    damaged_files,
    failed_files,
    move_failed=False,
    duration=0,
    show_details=True,
):
    checked = sum(counts.values())
    timing = f"in {format_duration(duration)}"
    passed = counts[ValidationStatus.OK]
    damaged = counts[ValidationStatus.READABLE_DAMAGED]
    corrupt = counts[ValidationStatus.CORRUPT]
    errors = counts[ValidationStatus.ERROR]
    skipped = counts[ValidationStatus.UNSUPPORTED]
    failed = corrupt + errors
    error_word = "error" if errors == 1 else "errors"

    if not damaged and not failed and not skipped:
        logging.log(
            logging.INFO,
            f"{checked} checked {timing} — all OK.",
            extra={"target": folder_path},
        )
        return

    message = (
        f"{checked} checked {timing} — {passed} passed, {damaged} readable damaged, "
        f"{failed} failed ({corrupt} corrupt, {errors} {error_word}), "
        f"{skipped} skipped."
    )

    details = []
    if skipped_extensions:
        details.append(
            (logging.WARNING, "SKIPPED: " + ", ".join(sorted(skipped_extensions)))
        )
    for damaged_file in sorted(damaged_files):
        details.append((logging.WARNING, f"DAMAGED: {damaged_file}"))
    for status, failed_file in sorted(failed_files):
        details.append((logging.ERROR, f"{status}: {failed_file}"))

    level = logging.ERROR if failed or move_failed else logging.WARNING
    logging.log(
        level,
        message,
        extra={"target": folder_path, "details": details if show_details else ()},
    )


def check_media_files(
    target, verbose=False, summary=None, move=False, excluded_paths=None, result_logs=None,
    show_details=True,
):
    summary = summary or RunSummary()
    file_target = os.path.isfile(target)
    moved_paths = set()
    excluded_paths = excluded_paths or set()
    result_logs = result_logs or {}
    if file_target:
        walks = [(os.path.dirname(target), [], [os.path.basename(target)])]
    else:
        walks = os.walk(target)

    for root, directories, files in walks:
        ignored_paths = moved_paths | excluded_paths
        files = [
            name for name in files
            if os.path.abspath(os.path.join(root, name)) not in ignored_paths
        ]
        if not files:
            continue
        folder_started = time.monotonic()
        should_move_files = move and not _is_in_move_folder(root)

        summary.inc("folders_scanned")
        counts = {status: 0 for status in ValidationStatus}
        skipped_extensions = set()
        damaged_files = []
        failed_files = []
        move_failed = False

        for name in sorted(files):
            summary.inc("scanned")
            file_path = os.path.join(root, name)
            status, _ = validate_media_file(file_path)
            _record_result(summary, status)
            counts[status] += 1
            if status in result_logs:
                result_logs[status].write(os.path.abspath(file_path) + "\n")

            if status is ValidationStatus.UNSUPPORTED:
                extension = os.path.splitext(name)[1].lower()
                skipped_extensions.add(extension or "[no extension]")
            elif status is ValidationStatus.READABLE_DAMAGED:
                if should_move_files:
                    destination, move_error = _move_flagged_file(file_path, status)
                    if move_error:
                        move_failed = True
                        summary.inc("move_errors")
                        damaged_files.append(f"{name} — move failed: {move_error}")
                    else:
                        summary.inc("moved")
                        moved_paths.add(os.path.abspath(destination))
                        damaged_files.append(_moved_file_detail(name, destination))
                else:
                    damaged_files.append(name)
            elif status in (ValidationStatus.CORRUPT, ValidationStatus.ERROR):
                if should_move_files and status is ValidationStatus.CORRUPT:
                    destination, move_error = _move_flagged_file(file_path, status)
                    if move_error:
                        move_failed = True
                        summary.inc("move_errors")
                        name = f"{name} — move failed: {move_error}"
                    else:
                        summary.inc("moved")
                        moved_paths.add(os.path.abspath(destination))
                        name = _moved_file_detail(name, destination)
                failed_files.append((status.value, name))

        # Publish paths before the folder completion line becomes visible.
        for result_log in result_logs.values():
            result_log.flush()
        _log_folder_result(
            os.path.basename(target) if file_target else os.path.relpath(root, target),
            counts,
            skipped_extensions,
            damaged_files,
            failed_files,
            move_failed,
            duration=time.monotonic() - folder_started,
            show_details=show_details,
        )

    return summary


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Validates one file or recursively validates a folder. "
            "Logs one aggregate result per folder."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("-v", "--version", action="version", version=f"ArchiveTools {__version__}")
    parser.add_argument("target", help="File or folder to validate")
    parser.add_argument(
        "--move",
        action="store_true",
        help="Move readable-damaged and corrupt files into DAMAGED and CORRUPT subfolders",
    )
    log_options = parser.add_mutually_exclusive_group()
    log_options.add_argument(
        "--logs", dest="log_mode", action="store_const", const="single",
        help="Save the console results in one log file",
    )
    log_options.add_argument(
        "--split-logs", dest="log_mode", action="store_const", const="split",
        help="Save simplified scan progress and separate CORRUPT, DAMAGED, and ERROR logs",
    )
    log_options.add_argument(
        "--all-logs", dest="log_mode", action="store_const", const="all",
        help="Save simplified scan progress and CORRUPT, DAMAGED, ERROR, SKIPPED, and OK logs",
    )
    parser.add_argument("--verbose", action="store_true", help="Enable verbose output")
    args = parser.parse_args()

    try:
        target_kind, target = resolve_target(args.target)
    except ValueError as exc:
        parser.error(str(exc))

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    else:
        logging.getLogger().setLevel(logging.INFO)
    logging.getLogger("PIL").setLevel(logging.WARNING)
    logging.getLogger("pillow_heif").setLevel(logging.WARNING)

    try:
        with _scan_logs(target, mode=args.log_mode) as (paths, result_logs):
            summary = check_media_files(
                target, verbose=args.verbose, move=args.move,
                excluded_paths=paths, result_logs=result_logs,
                show_details=args.log_mode not in ("split", "all"),
            )
            _write_result_summaries(summary, result_logs)
            _emit_summary(summary, target_kind, move=args.move)
    except OSError as exc:
        parser.exit(1, f"Could not complete scan logging: {exc}\n")


def _write_result_summaries(summary, result_logs):
    labels = {
        ValidationStatus.CORRUPT: ("corrupt file", "corrupt files"),
        ValidationStatus.READABLE_DAMAGED: ("readable-damaged file", "readable-damaged files"),
        ValidationStatus.UNSUPPORTED: ("skipped file", "skipped files"),
        ValidationStatus.ERROR: ("file with errors", "files with errors"),
        ValidationStatus.OK: ("OK file", "OK files"),
    }
    for status, stream in result_logs.items():
        count = summary[status.value.lower()] or 0
        singular, plural = labels[status]
        message = f"{count} {singular if count == 1 else plural}" if count else f"No {plural}"
        stream.write(f"SUMMARY: {message}.\n")
        stream.flush()


def _emit_summary(summary, target_kind, move=False):
    scanned = summary["scanned"] or 0
    ok = summary["ok"] or 0
    readable_damaged = summary["readable_damaged"] or 0
    corrupt = summary["corrupt"] or 0
    unsupported = summary["unsupported"] or 0
    errors = summary["error"] or 0
    corrupt_pct = (100.0 * corrupt / scanned) if scanned else 0.0
    error_word = "error" if errors == 1 else "errors"

    lines = [
        (
            f"Scanned {scanned} files in {summary.duration_hms} — "
            f"{ok} OK, {readable_damaged} readable damaged, {corrupt} corrupt ({corrupt_pct:.2f}%), "
            f"{unsupported} unsupported, {errors} {error_word}."
        )
    ]

    if move:
        moved = summary["moved"] or 0
        move_errors = summary["move_errors"] or 0
        moved_word = "file" if moved == 1 else "files"
        move_error_word = "error" if move_errors == 1 else "errors"
        lines.append(
            f"Moved {moved} flagged {moved_word} with "
            f"{move_errors} move {move_error_word}."
        )

    summary.emit_lines(
        lines,
        json_extra={
            "target_mode": target_kind,
            "scanned": scanned,
            "ok": ok,
            "readable_damaged": readable_damaged,
            "corrupt": corrupt,
            "unsupported": unsupported,
            "errors": errors,
            "moved": summary["moved"] or 0,
            "move_errors": summary["move_errors"] or 0,
        },
    )


if __name__ == "__main__":
    main()
