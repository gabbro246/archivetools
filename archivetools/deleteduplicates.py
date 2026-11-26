import os
import argparse
import logging
from collections import defaultdict
from archivetools import (
    __version__,
    get_dates_from_file,
    select_date,
    calculate_file_hash,
    MEDIA_EXTENSIONS,
    UNSUPPORTED_FILE_MESSAGE,
    RunSummary,
    resolve_target,
)


def _path_sort_key(path):
    absolute_path = os.path.abspath(path)
    return os.path.normcase(absolute_path), absolute_path


def _date_sort_value(value):
    try:
        value = value.timestamp()
    except AttributeError:
        pass
    except (OSError, OverflowError, TypeError, ValueError):
        return 0.0

    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def prioritize_file(files, mode="default", verbose=False):
    """
    Decide which file to KEEP among exact-duplicate files (same content hash).
    Preference:
      - Use select_date(mode) over detected dates; fall back to file mtime if none.
      - Keep OLDEST by default; keep NEWEST if mode == 'newest'.
    Returns the filepath to keep.
    """
    dated = []
    for f in files:
        try:
            dates = get_dates_from_file(f)
            sel = select_date(dates, mode=mode)
            if sel:
                _, dt = sel
            else:
                dt = None
        except Exception:
            dt = None
        if dt is None:
            try:
                dt = os.path.getmtime(f)
            except Exception:
                dt = 0
        dated.append((f, _date_sort_value(dt)))

    preferred_date = (
        max(date for _, date in dated)
        if mode == "newest"
        else min(date for _, date in dated)
    )
    tied_files = [f for f, date in dated if date == preferred_date]
    keep = min(tied_files, key=_path_sort_key)
    if verbose:
        logging.debug(
            "Keeping representative duplicate: %s",
            os.path.basename(keep),
            extra={'target': os.path.basename(keep)},
        )
    return keep


def process_duplicate_group(files, mode="default", dry_run=False, verbose=False, summary=None):
    """Keep the preferred file and remove every other file in one duplicate group."""
    s = summary
    keep = prioritize_file(files, mode=mode, verbose=verbose)
    to_delete = sorted((f for f in files if f != keep), key=_path_sort_key)

    for file_path in to_delete:
        try:
            size = os.path.getsize(file_path)
        except OSError:
            size = 0

        if dry_run:
            logging.info(
                "Would delete duplicate (kept %s)",
                keep,
                extra={'target': os.path.basename(file_path)},
            )
            continue

        try:
            os.remove(file_path)
            if s:
                s.inc('deleted')
                s.add_bytes('reclaimed_bytes', size)
            logging.info(
                "Deleted duplicate (kept %s)",
                os.path.basename(keep),
                extra={'target': os.path.basename(file_path)},
            )
        except Exception as e:
            logging.error(
                "Failed to delete duplicate: %s",
                e,
                extra={'target': os.path.basename(file_path)},
            )
            if s: s.inc('errors')

    return keep

def process_folder(folder_path, mode="default", dry_run=False, verbose=False, summary=None):
    s = summary
    # 1) Hash all media files (group by content hash)
    buckets = defaultdict(list)
    for root, _, files in os.walk(folder_path):
        for name in files:
            path = os.path.join(root, name)
            ext = os.path.splitext(name)[1].lower()
            if ext not in MEDIA_EXTENSIONS:
                continue
            if s: s.inc('scanned')
            try:
                h = calculate_file_hash(path)
                buckets[h].append(path)
                if s: s.inc('hashed')
                if verbose:
                    logging.debug("Hashed %s", path, extra={'target': name})
            except Exception as e:
                logging.error("Failed to hash file: %s", e, extra={'target': name})
                if s: s.inc('errors')

    # 2) For each hash-bucket with duplicates, choose one to keep and delete others
    largest_set = 0
    for digest, files in buckets.items():
        if len(files) <= 1:
            continue
        if s: s.inc('duplicate_sets')
        if len(files) > largest_set:
            largest_set = len(files)

        process_duplicate_group(
            files,
            mode=mode,
            dry_run=dry_run,
            verbose=verbose,
            summary=s,
        )

    # record a few metrics
    if s:
        s.set('largest_set', int(largest_set))
        s.set('mode', mode)

def process_file(file_path, mode="default", dry_run=False, verbose=False, summary=None):
    """Process the duplicate group containing the selected file."""
    s = summary
    name = os.path.basename(file_path)
    extension = os.path.splitext(name)[1].lower()
    if extension not in MEDIA_EXTENSIONS:
        logging.warning(UNSUPPORTED_FILE_MESSAGE, extra={'target': name})
        return

    try:
        anchor_hash = calculate_file_hash(file_path)
    except Exception as exc:
        logging.error("Failed to hash target file: %s", exc, extra={'target': name})
        if s: s.inc('errors')
        return

    file_path = os.path.abspath(file_path)
    candidates = [file_path]
    if s:
        s.inc('scanned')
        s.inc('hashed')

    parent = os.path.dirname(file_path)
    for root, _, files in os.walk(parent):
        for candidate_name in files:
            candidate = os.path.abspath(os.path.join(root, candidate_name))
            if candidate == file_path:
                continue
            candidate_ext = os.path.splitext(candidate_name)[1].lower()
            if candidate_ext not in MEDIA_EXTENSIONS:
                continue
            if s: s.inc('scanned')
            try:
                candidate_hash = calculate_file_hash(candidate)
                if s: s.inc('hashed')
            except Exception as exc:
                logging.error("Failed to hash file: %s", exc, extra={'target': candidate_name})
                if s: s.inc('errors')
                continue
            if candidate_hash == anchor_hash:
                candidates.append(candidate)
                if verbose:
                    logging.debug("Match by hash: %s", candidate, extra={'target': candidate_name})

    if len(candidates) <= 1:
        if s: s.set('largest_set', 1)
        logging.info("No duplicates found for this file.", extra={'target': name})
        return

    if s:
        s.inc('duplicate_sets')
        s.set('largest_set', len(candidates))
    process_duplicate_group(
        candidates,
        mode=mode,
        dry_run=dry_run,
        verbose=verbose,
        summary=s,
    )

def main():
    parser = argparse.ArgumentParser(
        description="Removes duplicate media. A file target processes its duplicate group; a folder target processes every group in its tree.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    parser.add_argument('-v', '--version', action='version', version=f'ArchiveTools {__version__}')
    parser.add_argument('target', help='Media file or folder tree to check')
    parser.add_argument(
        '--mode',
        type=str,
        default='default',
        choices=['default','oldest','newest','exif','ffprobe','sidecar','filename','folder','metadata'],
        help='Date selection strategy for prioritization'
    )
    parser.add_argument('--dry-run', action='store_true', help='Show what would be removed without deleting files')
    parser.add_argument('--verbose', action='store_true', help='Enable verbose output')
    args = parser.parse_args()

    try:
        target_kind, target = resolve_target(args.target)
    except ValueError as exc:
        parser.error(str(exc))

    logging.getLogger().setLevel(logging.DEBUG if args.verbose else logging.INFO)

    s = RunSummary()
    s.set('mode', args.mode)
    s.set('dry_run', bool(args.dry_run))

    logging.info("Processing %s", target_kind, extra={'target': os.path.basename(target)})
    if target_kind == 'file':
        process_file(target, mode=args.mode, dry_run=args.dry_run, verbose=args.verbose, summary=s)
    else:
        process_folder(target, mode=args.mode, dry_run=args.dry_run, verbose=args.verbose, summary=s)

    # end-of-run summary
    scanned = s['scanned'] or 0
    hashed = s['hashed'] or 0
    dup_sets = s['duplicate_sets'] or 0
    deleted = s['deleted'] or 0
    reclaimed_h = s.hbytes('reclaimed_bytes')
    largest = s['largest_set'] or 0
    errors = s['errors'] or 0

    line1 = f"Scanned {scanned} media files — computed {hashed} hashes in {s.duration_hms}."
    line2 = f"Duplicate sets found: {dup_sets}. Deleted {deleted} files, reclaimed {reclaimed_h}. Largest set size: {largest}."
    line3 = f"Mode: {s['mode']}. Dry-run: {'yes' if s['dry_run'] else 'no'}. Errors: {errors}."

    s.emit_lines([line1, line2, line3], json_extra={
        'target_mode': target_kind,
        'scanned': scanned,
        'hashed': hashed,
        'duplicate_sets': dup_sets,
        'deleted': deleted,
        'reclaimed_bytes': s['reclaimed_bytes'] or 0,
        'largest_set': largest,
        'errors': errors,
        'mode': s['mode'],
        'dry_run': s['dry_run'],
    })

if __name__ == "__main__":
    main()
