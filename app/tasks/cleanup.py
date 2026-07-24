"""
Garbage-collection task that removes orphaned files from managed directories.

Trigger manually via Celery::

    celery -A app.core.celery_app call app.tasks.cleanup.cleanup_orphaned_files

Or add a beat schedule for periodic runs.
"""

import logging
import os
import time

from app.core.celery_app import celery_app
from app.core.config import settings
from app.core.database import SyncSessionLocal
from app.models.dataset import Dataset
from app.models.certificate import Certificate
from sqlalchemy import select

logger = logging.getLogger(__name__)


def _live_paths() -> set[str]:
    """Return the set of paths referenced by *any* dataset or certificate (including deleted)."""
    with SyncSessionLocal() as db:
        dataset_rows = db.execute(
            select(Dataset.file_path, Dataset.image_url)
        ).fetchall()
        cert_rows = db.execute(
            select(Certificate.pdf_path)
        ).fetchall()
    paths: set[str] = set()
    for file_path, image_url in dataset_rows:
        if file_path and os.path.exists(str(file_path)):
            paths.add(str(file_path))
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

    now = time.time()

    def _should_delete(path: str) -> bool:
        """True if file is orphaned AND old enough."""
        return str(path) not in keeper

    def _delete_if_ready(path: str) -> bool:
        nonlocal skipped_recent
        if _is_too_recent(path, min_age_seconds):
            skipped_recent += 1
            logger.debug("Skipping recent file: %s", path)
            return False
        return _rm(path, dry_run)

    # --- UPLOAD_DIR: dataset images ---
    upload_dir = settings.UPLOAD_DIR
    if upload_dir.exists():
        for entry in upload_dir.iterdir():
            if entry.is_file() and _should_delete(str(entry)):
                if _delete_if_ready(str(entry)):
                    removed += 1

    # --- PROCESSED_DIR: anonymized output files ---
    processed_dir = settings.PROCESSED_DIR
    if processed_dir.exists():
        for entry in processed_dir.iterdir():
            if entry.is_file() and _should_delete(str(entry)):
                if _delete_if_ready(str(entry)):
                    removed += 1

    # --- CERTIFICATES_DIR: orphaned PDFs that no certificate references ---
    cert_dir = settings.CERTIFICATES_DIR
    if cert_dir.exists():
        for entry in cert_dir.iterdir():
            if entry.is_file() and _should_delete(str(entry)):
                if _delete_if_ready(str(entry)):
                    removed += 1

    # --- TEMP_DIR: all files are disposable, but skip recent ones ---
    temp_dir = settings.TEMP_DIR
    if temp_dir.exists():
        for entry in temp_dir.iterdir():
            if entry.is_file():
                if _is_too_recent(str(entry), min_age_seconds):
                    skipped_recent += 1
                    logger.debug("Skipping recent temp file: %s", entry)
                    continue
                if _rm(str(entry), dry_run):
                    removed += 1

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
