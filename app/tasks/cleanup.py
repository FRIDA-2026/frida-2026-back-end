"""
Garbage-collection task that removes orphaned files from managed directories.

Trigger manually via Celery::

    celery -A app.core.celery_app call app.tasks.cleanup.cleanup_orphaned_files

Or add a beat schedule for periodic runs.
"""

import logging
import os
import time

from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.config import settings
from app.core.database import SyncSessionLocal
from app.models.certificate import Certificate
from app.models.dataset import Dataset

logger = logging.getLogger(__name__)


def _live_paths() -> set[str]:
    """Return the set of paths referenced by *any* dataset or certificate (including deleted)."""
    with SyncSessionLocal() as db:
        dataset_rows = db.execute(select(Dataset.canonical_path, Dataset.image_url)).fetchall()
        cert_rows = db.execute(select(Certificate.pdf_path)).fetchall()
    paths: set[str] = set()
    for canonical_path, image_url in dataset_rows:
        if canonical_path and os.path.exists(str(canonical_path)):
            paths.add(str(canonical_path))
        if image_url:
            image_path = str(settings.UPLOAD_DIR / image_url.split("/")[-1])
            if os.path.exists(image_path):
                paths.add(image_path)
    for (pdf_path,) in cert_rows:
        if pdf_path and os.path.exists(str(pdf_path)):
            paths.add(str(pdf_path))
    return paths


def _is_too_recent(path: str, min_age_seconds: int) -> bool:
    """True if the file was modified less than *min_age_seconds* ago."""
    try:
        age = time.time() - os.path.getmtime(path)
        return age < min_age_seconds
    except OSError:
        return False


def _rm(path: str, dry_run: bool) -> bool:
    """Remove a file. Returns True on success."""
    if dry_run:
        logger.info("[DRY-RUN] Would remove: %s", path)
        return True
    try:
        os.remove(path)
        logger.info("Removed: %s", path)
        return True
    except OSError as e:
        logger.warning("Failed to remove %s: %s", path, e)
        return False


def _scan_and_clean(
    scan_dir, keeper: set, min_age_seconds: int, dry_run: bool, is_temp: bool = False
) -> tuple[int, int]:
    """Scan *scan_dir* and remove files not in *keeper* (or all files if *is_temp*)."""
    removed = 0
    skipped_recent = 0
    if not scan_dir.exists():
        return removed, skipped_recent
    for entry in scan_dir.iterdir():
        if not entry.is_file():
            continue
        if not is_temp and str(entry) in keeper:
            continue
        if _is_too_recent(str(entry), min_age_seconds):
            skipped_recent += 1
            logger.debug("Skipping recent file: %s", entry)
            continue
        if _rm(str(entry), dry_run):
            removed += 1
    return removed, skipped_recent


@celery_app.task(bind=True, name="app.tasks.cleanup.cleanup_orphaned_files")
def cleanup_orphaned_files(self, dry_run: bool = False, min_age_seconds: int = 300):
    """
    Remove files in UPLOAD_DIR and PROCESSED_DIR that are not referenced
    by any dataset, skipping files modified within *min_age_seconds*
    (default 300 = 5 min) to avoid racing with in-progress uploads/processing.

    Also cleans TEMP_DIR entirely, but only files older than *min_age_seconds*
    to avoid deleting in-flight encrypted uploads.

    Set *dry_run* to True to log what would be deleted without touching disk.
    """
    if min_age_seconds < 0:
        min_age_seconds = 0

    keeper = _live_paths()
    removed = 0
    skipped_recent = 0

    # ponytail: extracted _scan_and_clean replaces 4 nearly identical dir-scan blocks
    for scan_dir, is_temp in (
        (settings.UPLOAD_DIR, False),
        (settings.PROCESSED_DIR, False),
        (settings.CERTIFICATES_DIR, False),
        (settings.TEMP_DIR, True),
    ):
        r, s = _scan_and_clean(scan_dir, keeper, min_age_seconds, dry_run, is_temp)
        removed += r
        skipped_recent += s

    logger.info(
        "Orphan cleanup %s: %d file(s) removed, %d skipped (too recent).",
        "dry-run" if dry_run else "completed",
        removed,
        skipped_recent,
    )
    return {
        "removed": removed,
        "skipped_recent": skipped_recent,
        "dry_run": dry_run,
        "min_age_seconds": min_age_seconds,
    }
