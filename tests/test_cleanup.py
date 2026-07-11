import pytest
from pathlib import Path
from app.tasks.cleanup import cleanup_orphaned_files


class TestOrphanCleanup:
    def test_dry_run_no_files(self, tmp_path, monkeypatch):
        """Dry-run on empty dirs removes nothing."""
        monkeypatch.setattr("app.tasks.cleanup._live_paths", lambda: set())
        monkeypatch.setattr("app.tasks.cleanup.settings.UPLOAD_DIR", tmp_path / "uploads")
        monkeypatch.setattr("app.tasks.cleanup.settings.PROCESSED_DIR", tmp_path / "processed")
        monkeypatch.setattr("app.tasks.cleanup.settings.TEMP_DIR", tmp_path / "temp")
        for d in ["uploads", "processed", "temp"]:
            (tmp_path / d).mkdir()

        result = cleanup_orphaned_files(dry_run=True)
        assert result["removed"] == 0
        assert result["dry_run"] is True

    def test_removes_orphaned_files(self, tmp_path, monkeypatch):
        """Orphaned files are removed; referenced files are kept."""
        uploads = tmp_path / "uploads"
        processed = tmp_path / "processed"
        temp = tmp_path / "temp"
        for d in [uploads, processed, temp]:
            d.mkdir()

        # Files on disk
        kept_image = uploads / "kept.png"
        orphan_image = uploads / "orphan.png"
        kept_csv = processed / "kept.csv"
        orphan_csv = processed / "orphan.csv"
        temp_file = temp / "scratch.tmp"
        for f in [kept_image, orphan_image, kept_csv, orphan_csv, temp_file]:
            f.write_text("content")

        # Patch _live_paths to claim the "kept" ones
        monkeypatch.setattr(
            "app.tasks.cleanup._live_paths",
            lambda: {str(kept_image), str(kept_csv)},
        )
        monkeypatch.setattr("app.tasks.cleanup.settings.UPLOAD_DIR", uploads)
        monkeypatch.setattr("app.tasks.cleanup.settings.PROCESSED_DIR", processed)
        monkeypatch.setattr("app.tasks.cleanup.settings.TEMP_DIR", temp)

        result = cleanup_orphaned_files(dry_run=False)
        assert result["removed"] == 3  # orphan.png + orphan.csv + scratch.tmp
        assert kept_image.exists()
        assert kept_csv.exists()
        assert not orphan_image.exists()
        assert not orphan_csv.exists()
        assert not temp_file.exists()

    def test_dry_run_does_not_remove(self, tmp_path, monkeypatch):
        """Dry-run logs but keeps files on disk."""
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        orphan = uploads / "orphan.png"
        orphan.write_text("x")
        monkeypatch.setattr("app.tasks.cleanup._live_paths", lambda: set())
        monkeypatch.setattr("app.tasks.cleanup.settings.UPLOAD_DIR", uploads)
        monkeypatch.setattr(
            "app.tasks.cleanup.settings.PROCESSED_DIR", tmp_path / "processed"
        )
        monkeypatch.setattr(
            "app.tasks.cleanup.settings.TEMP_DIR", tmp_path / "temp"
        )
        (tmp_path / "processed").mkdir()
        (tmp_path / "temp").mkdir()

        result = cleanup_orphaned_files(dry_run=True)
        assert result["removed"] == 1
        assert result["dry_run"] is True
        assert orphan.exists()  # still there
