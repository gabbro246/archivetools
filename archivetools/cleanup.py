import os
import argparse
import logging
import shutil
from archivetools import __version__, SIDECAR_EXTENSIONS, JUNK_FILENAMES, JUNK_PREFIXES, RunSummary, resolve_target


APPLEDOUBLE_MAGIC = b'\x00\x05\x16\x07'


def is_empty_file(path):
    return os.path.getsize(path) == 0


def is_appledouble_file(path):
    """Return whether a file has the AppleDouble signature used by macOS metadata files."""
    try:
        with open(path, 'rb') as candidate:
            return candidate.read(len(APPLEDOUBLE_MAGIC)) == APPLEDOUBLE_MAGIC
    except (OSError, TypeError):
        return False


def is_junk_file(filename, path=None):
    if filename in JUNK_FILENAMES:
        return True
    for prefix in JUNK_PREFIXES:
        if not filename.startswith(prefix):
            continue
        if prefix == '._':
            return bool(path and os.path.isfile(path) and is_appledouble_file(path))
        return True
    return False


def _should_check_file(filename):
    if not filename.startswith('.') or filename in JUNK_FILENAMES:
        return True
    return any(filename.startswith(prefix) for prefix in JUNK_PREFIXES)


def _folder_size_bytes(path):
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            fp = os.path.join(root, name)
            try:
                total += os.path.getsize(fp)
            except OSError:
                pass
    return total


def cleanup_files(folder, verbose=False, summary=None, dry_run=False):
    removed_files = []
    removed_folders = []
    planned_files = set()
    planned_folders = set()
    planned_junk_folders = set()
    s = summary  # optional RunSummary

    def remove_file(file_path, name, kind, description):
        try:
            try:
                size = os.path.getsize(file_path)
            except OSError:
                size = 0
            if verbose:
                action = 'Would delete' if dry_run else 'Deleting'
                logging.debug(f"{action} {description}: {file_path}", extra={'target': name})
            if not dry_run:
                os.remove(file_path)
            planned_files.add(file_path)
            removed_files.append(file_path)
            if s:
                s.inc('files_removed')
                s.inc(kind)
                s.add_bytes('freed_bytes', size)
            action = 'Would delete' if dry_run else 'Deleted'
            logging.info(f"{action} {description}.", extra={'target': name})
        except Exception as e:
            logging.error(f"Error deleting file: {e}", extra={'target': name})
            if s:
                s.inc('errors')

    def remove_folder(dir_path, name, kind, description, size=0):
        try:
            if verbose:
                action = 'Would delete' if dry_run else 'Deleting'
                logging.debug(f"{action} {description}: {dir_path}", extra={'target': name})
            if not dry_run:
                if kind == 'junk_folders_removed':
                    shutil.rmtree(dir_path)
                else:
                    os.rmdir(dir_path)
            planned_folders.add(dir_path)
            removed_folders.append(dir_path)
            if s:
                s.inc('folders_removed')
                s.inc(kind)
                s.add_bytes('freed_bytes', size)
            action = 'Would delete' if dry_run else 'Deleted'
            logging.info(f"{action} {description}.", extra={'target': name})
            return True
        except Exception as e:
            logging.error(f"Error deleting folder: {e}", extra={'target': name})
            if s:
                s.inc('errors')
            return False

    # First pass: Remove junk and empty sidecar files, junk folders
    for root, dirs, files in os.walk(folder, topdown=True):
        # Ignore unrelated hidden items, but retain known junk candidates so the
        # cleanup rules can inspect them.
        dirs[:] = [d for d in dirs if not d.startswith('.') or d in JUNK_FILENAMES]
        files = [f for f in files if _should_check_file(f)]

        for name in files:
            file_path = os.path.join(root, name)
            ext = os.path.splitext(name)[1].lower()
            if ext in SIDECAR_EXTENSIONS and is_empty_file(file_path):
                remove_file(
                    file_path, name, 'empty_sidecars_removed', 'empty sidecar file'
                )
            elif is_junk_file(name, file_path):
                remove_file(file_path, name, 'junk_files_removed', 'junk file')

        for d in dirs[:]:
            dir_path = os.path.join(root, d)
            if is_junk_file(d, dir_path):
                size = _folder_size_bytes(dir_path)
                removed = remove_folder(
                    dir_path, d, 'junk_folders_removed', 'junk folder', size=size
                )
                if removed:
                    planned_junk_folders.add(dir_path)
                    dirs.remove(d)

    def inside_planned_junk_folder(path):
        return any(
            path == junk_folder or path.startswith(junk_folder + os.sep)
            for junk_folder in planned_junk_folders
        )

    # Second pass: Remove all empty folders (bottom-up). During a dry run,
    # consider files and folders selected above absent so cascading empty-folder
    # removals are included in the preview.
    for root, dirs, _ in os.walk(folder, topdown=False):
        if inside_planned_junk_folder(root):
            continue
        for d in dirs:
            dir_path = os.path.join(root, d)
            if dir_path in planned_folders or inside_planned_junk_folder(dir_path):
                continue
            try:
                entries = os.listdir(dir_path)
                if dry_run:
                    entries = [
                        entry for entry in entries
                        if os.path.join(dir_path, entry) not in planned_files
                        and os.path.join(dir_path, entry) not in planned_folders
                    ]
                if not entries:
                    remove_folder(
                        dir_path, d, 'empty_folders_removed', 'empty folder'
                    )
            except Exception as e:
                logging.error(f"Error deleting folder: {e}", extra={'target': d})
                if s:
                    s.inc('errors')

    if verbose:
        action = 'would remove' if dry_run else 'removed'
        logging.debug(
            f"Cleanup finished. It {action} {len(removed_files)} files and "
            f"{len(removed_folders)} folders.",
            extra={'target': os.path.basename(folder)}
        )


def remove_empty_parent_directories(file_path, verbose=False, summary=None, dry_run=False):
    """Remove only the ancestor chain made empty by removing ``file_path``."""
    s = summary
    planned_child = os.path.abspath(file_path)
    current = os.path.dirname(planned_child)

    while current != os.path.dirname(current):
        try:
            entries = [os.path.join(current, entry) for entry in os.listdir(current)]
            if dry_run:
                entries = [entry for entry in entries if entry != planned_child]
            if entries:
                break

            name = os.path.basename(current)
            if verbose:
                action = 'Would delete' if dry_run else 'Deleting'
                logging.debug(
                    f"{action} empty parent folder: {current}",
                    extra={'target': name},
                )
            if not dry_run:
                os.rmdir(current)
            if s:
                s.inc('folders_removed')
                s.inc('empty_folders_removed')
            action = 'Would delete' if dry_run else 'Deleted'
            logging.info(f"{action} empty folder.", extra={'target': name})

            planned_child = current
            current = os.path.dirname(current)
        except OSError as exc:
            logging.error(f"Error deleting folder: {exc}", extra={'target': os.path.basename(current)})
            if s:
                s.inc('errors')
            break


def cleanup_file(file_path, verbose=False, summary=None, dry_run=False):
    """Evaluate only the named file for the same cleanup rules."""
    s = summary
    name = os.path.basename(file_path)
    ext = os.path.splitext(name)[1].lower()

    if ext in SIDECAR_EXTENSIONS and is_empty_file(file_path):
        kind = 'empty_sidecars_removed'
        description = 'empty sidecar file'
    elif is_junk_file(name, file_path):
        kind = 'junk_files_removed'
        description = 'junk file'
    else:
        if verbose:
            logging.debug("No cleanup action for file.", extra={'target': name})
        logging.info("No cleanup needed for this file.", extra={'target': name})
        return

    try:
        size = os.path.getsize(file_path)
        if verbose:
            action = 'Would delete' if dry_run else 'Deleting'
            logging.debug(f"{action} file: {file_path}", extra={'target': name})
        if not dry_run:
            os.remove(file_path)
        if s:
            s.inc('files_removed')
            s.inc(kind)
            s.add_bytes('freed_bytes', size)
        action = 'Would delete' if dry_run else 'Deleted'
        logging.info(f"{action} {description}.", extra={'target': name})
        remove_empty_parent_directories(
            file_path,
            verbose=verbose,
            summary=s,
            dry_run=dry_run,
        )
    except Exception as e:
        logging.error(f"Error deleting file: {e}", extra={'target': name})
        if s:
            s.inc('errors')


def main():
    parser = argparse.ArgumentParser(
        description="Cleans one file or recursively cleans a folder. Deletes empty sidecars, junk files/folders, and empty folders.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    parser.add_argument('-v', '--version', action='version', version=f'ArchiveTools {__version__}')
    parser.add_argument('target', help='File or folder to clean')
    parser.add_argument('--dry-run', action='store_true', help='Show what would be removed without deleting anything')
    parser.add_argument('--verbose', action='store_true', help='Enable verbose output')
    args = parser.parse_args()

    try:
        target_kind, target = resolve_target(args.target)
    except ValueError as exc:
        parser.error(str(exc))

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    else:
        logging.getLogger().setLevel(logging.INFO)

    # Summary tracker
    s = RunSummary()
    s.set('dry_run', bool(args.dry_run))

    if target_kind == 'file':
        cleanup_file(target, verbose=args.verbose, summary=s, dry_run=args.dry_run)
    else:
        cleanup_files(target, verbose=args.verbose, summary=s, dry_run=args.dry_run)

    # Emit end-of-run summary
    files_removed = s['files_removed'] or 0
    junk_files_removed = s['junk_files_removed'] or 0
    empty_sidecars_removed = s['empty_sidecars_removed'] or 0
    folders_removed = s['folders_removed'] or 0
    junk_folders_removed = s['junk_folders_removed'] or 0
    empty_folders_removed = s['empty_folders_removed'] or 0
    freed_h = s.hbytes('freed_bytes')
    errors = s['errors'] or 0

    action = 'Would remove' if args.dry_run else 'Removed'
    line1 = (
        f"{action} {files_removed} file(s) "
        f"({junk_files_removed} junk, {empty_sidecars_removed} empty sidecars) and "
        f"{folders_removed} folder(s) ({junk_folders_removed} junk, {empty_folders_removed} empty) "
        f"in {s.duration_hms}."
    )
    freed_label = 'Would free' if args.dry_run else 'Freed'
    line2 = f"{freed_label} {freed_h}. Dry-run: {'yes' if args.dry_run else 'no'}. Errors: {errors}."

    s.emit_lines([line1, line2], json_extra={
        'target_mode': target_kind,
        'files_removed': files_removed,
        'junk_files_removed': junk_files_removed,
        'empty_sidecars_removed': empty_sidecars_removed,
        'folders_removed': folders_removed,
        'junk_folders_removed': junk_folders_removed,
        'empty_folders_removed': empty_folders_removed,
        'freed_bytes': s['freed_bytes'] or 0,
        'dry_run': s['dry_run'],
        'errors': errors,
    })


if __name__ == "__main__":
    main()
