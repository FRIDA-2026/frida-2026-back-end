import os
import time
import pytest
from app.tasks.cleanup import cleanup_orphaned_files, _is_too_recent


class TestIsTooRecent:
    def test_recent_file(self, tmp_path):
        f = tmp_path / "fresh.txt"
        f.write_text("x")
        assert _is_too_recent(str(f), min_age_seconds=300)

    def test_old_file(self, tmp_path):
        f = tmp_path / "old.txt"
        f.write_text("x")
        os.utime(str(f), (time.time() - 600, time.time() - 600))
        assert not _is_too_recent(str(f), min_age_seconds=300)

    def test_zero_grace_allows_all(self, tmp_path):
        f = tmp_path / "fresh.txt"
        f.write_text("x")
        assert not _is_too_recent(str(f), min_age_seconds=0)


class TestOrphanCleanup:
    def test_dry_run_no_files(self, tmp_path, monkeypatch):
        """Dry-run on empty dirs removes nothing."""
        monkeypatch.setattr("app.tasks.cleanup._live_paths", lambda: set())
        monkeypatch.setattr("app.tasks.cleanup.settings.UPLOAD_DIR", tmp_path / "uploads")
        monkeypatch.setattr("app.tasks.cleanup.settings.PROCESSED_DIR", tmp_path / "processed")
        monkeypatch.setattr("app.tasks.cleanup.settings.TEMP_DIR", tmp_path / "temp")
        monkeypatch.setattr("app.tasks.cleanup.settings.CERTIFICATES_DIR", tmp_path / "certificates")
        for d in ["uploads", "processed", "temp", "certificates"]:
            (tmp_path / d).mkdir()

        result = cleanup_orphaned_files(dry_run=True, min_age_seconds=0)
        assert result["removed"] == 0
        assert result["skipped_recent"] == 0

    def test_removes_orphaned_files(self, tmp_path, monkeypatch):
        """Orphaned files are removed; referenced files are kept."""
        uploads = tmp_path / "uploads"
        processed = tmp_path / "processed"
        temp = tmp_path / "temp"
        for d in [uploads, processed, temp]:
            d.mkdir()

        kept_image = uploads / "kept.png"
        orphan_image = uploads / "orphan.png"
        kept_csv = processed / "kept.csv"
        orphan_csv = processed / "orphan.csv"
        temp_file = temp / "scratch.tmp"
        for f in [kept_image, orphan_image, kept_csv, orphan_csv, temp_file]:
            f.write_text("content")
            os.utime(str(f), (time.time() - 600, time.time() - 600))

        monkeypatch.setattr(
            "app.tasks.cleanup._live_paths",
            lambda: {str(kept_image), str(kept_csv)},
        )
        monkeypatch.setattr("app.tasks.cleanup.settings.UPLOAD_DIR", uploads)
        monkeypatch.setattr("app.tasks.cleanup.settings.PROCESSED_DIR", processed)
        monkeypatch.setattr("app.tasks.cleanup.settings.TEMP_DIR", temp)
        monkeypatch.setattr("app.tasks.cleanup.settings.CERTIFICATES_DIR", tmp_path / "certificates")
        (tmp_path / "certificates").mkdir()

        result = cleanup_orphaned_files(dry_run=False, min_age_seconds=0)
        assert result["removed"] == 3
        assert kept_image.exists()
        assert kept_csv.exists()
        assert not orphan_image.exists()
        assert not orphan_csv.exists()
        assert not temp_file.exists()

    def test_skips_recent_files(self, tmp_path, monkeypatch):
        """Files modified within min_age_seconds are skipped."""
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        recent = uploads / "fresh.csv"
        recent.write_text("content")
        # file is brand-new, within the default 300s grace

        monkeypatch.setattr("app.tasks.cleanup._live_paths", lambda: set())
        monkeypatch.setattr("app.tasks.cleanup.settings.UPLOAD_DIR", uploads)
        monkeypatch.setattr(
            "app.tasks.cleanup.settings.PROCESSED_DIR", tmp_path / "processed"
        )
        monkeypatch.setattr(
            "app.tasks.cleanup.settings.TEMP_DIR", tmp_path / "temp"
        )
        monkeypatch.setattr("app.tasks.cleanup.settings.CERTIFICATES_DIR", tmp_path / "certificates")
        (tmp_path / "processed").mkdir()
        (tmp_path / "temp").mkdir()
        (tmp_path / "certificates").mkdir()

        result = cleanup_orphaned_files(dry_run=False)
        assert result["removed"] == 0
        assert result["skipped_recent"] == 1
        assert result["min_age_seconds"] == 300
        assert recent.exists()

    def test_skips_recent_temp_files(self, tmp_path, monkeypatch):
        """Recent temp files are not deleted."""
        temp = tmp_path / "temp"
        temp.mkdir()
        recent = temp / "in_progress.enc"
        recent.write_text("data")

        monkeypatch.setattr("app.tasks.cleanup._live_paths", lambda: set())
        monkeypatch.setattr(
            "app.tasks.cleanup.settings.UPLOAD_DIR", tmp_path / "uploads"
        )
        monkeypatch.setattr(
            "app.tasks.cleanup.settings.PROCESSED_DIR", tmp_path / "processed"
        )
        monkeypatch.setattr("app.tasks.cleanup.settings.TEMP_DIR", temp)
        monkeypatch.setattr("app.tasks.cleanup.settings.CERTIFICATES_DIR", tmp_path / "certificates")
        (tmp_path / "uploads").mkdir()
        (tmp_path / "processed").mkdir()
        (tmp_path / "certificates").mkdir()

        result = cleanup_orphaned_files(dry_run=False)
        assert result["removed"] == 0
        assert result["skipped_recent"] == 1
        assert recent.exists()

    def test_dry_run_does_not_remove(self, tmp_path, monkeypatch):
        """Dry-run logs but keeps files on disk."""
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        orphan = uploads / "orphan.png"
        orphan.write_text("x")
        os.utime(str(orphan), (time.time() - 600, time.time() - 600))

        monkeypatch.setattr("app.tasks.cleanup._live_paths", lambda: set())
        monkeypatch.setattr("app.tasks.cleanup.settings.UPLOAD_DIR", uploads)
        monkeypatch.setattr(
            "app.tasks.cleanup.settings.PROCESSED_DIR", tmp_path / "processed"
        )
        monkeypatch.setattr(
            "app.tasks.cleanup.settings.TEMP_DIR", tmp_path / "temp"
        )
        monkeypatch.setattr("app.tasks.cleanup.settings.CERTIFICATES_DIR", tmp_path / "certificates")
        (tmp_path / "processed").mkdir()
        (tmp_path / "temp").mkdir()
        (tmp_path / "certificates").mkdir()

        result = cleanup_orphaned_files(dry_run=True, min_age_seconds=0)
        assert result["removed"] == 1
        assert result["dry_run"] is True
        assert orphan.exists()


class TestCertificateCleanup:
    def test_keeps_referenced_certificate_pdf(self, tmp_path, monkeypatch):
        """A PDF referenced by a Certificate row must survive cleanup."""
        certs = tmp_path / "certificates"
        uploads = tmp_path / "uploads"
        processed = tmp_path / "processed"
        temp = tmp_path / "temp"
        for d in [certs, uploads, processed, temp]:
            d.mkdir()

        referenced_pdf = certs / "certificate_abc.pdf"
        referenced_pdf.write_text("content")
        orphaned_pdf = certs / "orphaned.pdf"
        orphaned_pdf.write_text("content")
        for f in [referenced_pdf, orphaned_pdf]:
            os.utime(str(f), (time.time() - 600, time.time() - 600))

        monkeypatch.setattr(
            "app.tasks.cleanup._live_paths",
            lambda: {str(referenced_pdf)},
        )
        monkeypatch.setattr("app.tasks.cleanup.settings.CERTIFICATES_DIR", certs)
        monkeypatch.setattr("app.tasks.cleanup.settings.UPLOAD_DIR", uploads)
        monkeypatch.setattr("app.tasks.cleanup.settings.PROCESSED_DIR", processed)
        monkeypatch.setattr("app.tasks.cleanup.settings.TEMP_DIR", temp)

        result = cleanup_orphaned_files(dry_run=False, min_age_seconds=0)
        assert result["removed"] == 1  # only the orphan
        assert referenced_pdf.exists()
        assert not orphaned_pdf.exists()
