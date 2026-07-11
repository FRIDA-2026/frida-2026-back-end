"""
Garbage-collection task that removes orphaned files from managed directories.

Trigger manually via Celery::

    celery -A app.core.celery_app call app.tasks.cleanup.cleanup_orphaned_files

Or add a beat schedule for periodic runs.
"""

import logging
import os

from app.core.celery_app import celery_app
from app.core.config import settings
from app.core.database import SyncSessionLocal
from app.models.dataset import Dataset
from sqlalchemy import select

logger = logging.getLogger(__name__)


def _live_paths() -> set[str]:
    """Return the set of paths referenced by *any* dataset (including deleted)."""
    with SyncSessionLocal() as db:
        rows = db.execute(
            select(Dataset.file_path, Dataset.image_url)
        ).fetchall()
    paths: set[str] = set()
    for file_path, image_url in rows:
        if file_path and os.path.exists(str(file_path)):
            paths.add(str(file_path))
        if image_url:
            image_path = str(settings.UPLOAD_DIR / image_url.split("/")[-1])
            if os.path.exists(image_path):
                paths.add(image_path)
    return paths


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
def cleanup_orphaned_files(self, dry_run: bool = False):
    """
    Remove files in UPLOAD_DIR and PROCESSED_DIR that are not referenced
    by any dataset. Also cleans TEMP_DIR entirely (temp files are always
    disposable).

    Set *dry_run* to True to log what would be deleted without touching disk.
    """
    keeper = _live_paths()
    removed = 0

    # --- UPLOAD_DIR: dataset images ---
    upload_dir = settings.UPLOAD_DIR
    if upload_dir.exists():
        for entry in upload_dir.iterdir():
            if entry.is_file() and str(entry) not in keeper:
                if _rm(str(entry), dry_run):
                    removed += 1

    # --- PROCESSED_DIR: anonymized output files ---
    processed_dir = settings.PROCESSED_DIR
    if processed_dir.exists():
        for entry in processed_dir.iterdir():
            if entry.is_file() and str(entry) not in keeper:
                if _rm(str(entry), dry_run):
                    removed += 1

    # --- TEMP_DIR: always disposable ---
    temp_dir = settings.TEMP_DIR
    if temp_dir.exists():
        for entry in temp_dir.iterdir():
            if entry.is_file():
                if _rm(str(entry), dry_run):
                    removed += 1

    logger.info(
        "Orphan cleanup %s: %d file(s) removed.",
        "dry-run" if dry_run else "completed",
        removed,
    )
    return {"removed": removed, "dry_run": dry_run}
