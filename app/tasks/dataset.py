import contextlib
import io
import itertools
import logging
import os
import time
import uuid

import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.config import settings
from app.core.database import SyncSessionLocal
from app.core.encryption import DecryptedReader, decrypt_stream, destroy_key_sync, get_key_sync
from app.core.exceptions import (
    ColumnsNotFoundException,
    DatasetValidationException,
    FileNotFoundException,
    MalformedDatasetException,
)
from app.models.background_task import BackgroundTask, TaskStatus
from app.models.dataset import Dataset, DatasetStatus
from app.schemas.anonymization import MaskingConfig
from app.services.formats.base import Format, FormatReader, FormatRegistry
from app.services.strategies import (
    DatasetMaskingStrategy,
    MaskingRegistry,
    MaskingStrategy,
    StreamableDatasetMaskingStrategy,
)
from app.services.timing import JobTiming, utc_now
from app.tasks.certificate import generate_certificate_for_dataset

logger = logging.getLogger(__name__)

# ponytail: sniff enough decrypted bytes for format detection without
# materialising the whole file. 4KB is generous past the 128-byte sniff
# buffer, so the first chunk always covers detection + a header row.
_SNIFF_DECRYPTED_BYTES = 4096


def _job_timing(task_id: str | None, dataset_id: int) -> JobTiming | None:
    if not task_id:
        return None
    with SyncSessionLocal() as db:
        task = db.execute(select(BackgroundTask).where(BackgroundTask.task_id == task_id)).scalar_one_or_none()
        if task:
            timing = JobTiming(task_id, dataset_id, (task.meta_data or {}).get("timing"))
            timing.record_queue_wait()
            return timing
    return None


def _read_validation_header(
    temp_path: str,
    key: bytes | None,
    fmt: Format,
    dataset_id: int,
    encrypted: bool,
    sniff_buf: io.BytesIO,
) -> pl.DataFrame:
    """Read a header without treating a partial format signature as a full file."""
    format_reader = FormatRegistry.get_reader(fmt)
    if format_reader.requires_seekable_source:
        with _open_decrypted_source(temp_path, key, fmt, dataset_id, encrypted) as source:
            return format_reader.read(source, n_rows=1)

    sniff_buf.seek(0)
    return format_reader.read(sniff_buf, n_rows=1)


@celery_app.task(bind=True, name="app.tasks.dataset.process_csv")
def process_dataset_task(  # noqa: C901
    self,
    dataset_id: int,
    temp_path: str,
    encryption_token: str | None,
    task_id: str | None = None,
    encrypted: bool = True,
    standalone: bool = False,
):
    """
    Validates an encrypted dataset using FormatReader.detect + reader.read.
    Decrypts in memory only — plaintext never touches disk.

    When ``standalone=True`` (two-phase pipeline), the full file is decrypted,
    converted to a raw canonical Parquet, and the dataset status is set to
    UPLOADED. The caller does *not* chain an anonymization task afterwards.

    When ``standalone=False`` (one-shot chain), CSV validates its header from a
    small decrypted prefix. Formats requiring random access validate against a
    full in-memory decrypted source; full data processing still happens later
    in ``anonymize_and_persist_task``.
    """
    logger.info(f"Started processing dataset {dataset_id} from {temp_path} (standalone={standalone})")
    timing = _job_timing(task_id, dataset_id)

    try:
        _update_task_status(task_id, TaskStatus.PROCESSING.value, progress=5, stage="validating")

        if not os.path.exists(temp_path):
            raise FileNotFoundException(f"File not found at {temp_path}")

        file_size_mb = os.path.getsize(temp_path) / (1024 * 1024)
        logger.info(f"Dataset {dataset_id}: File size {file_size_mb:.2f}MB")

        self.update_state(
            state="PROGRESS",
            meta={"stage": "validating", "dataset_id": dataset_id},
        )

        key = get_key_sync(encryption_token) if encrypted else None

        with open(temp_path, "rb") as f:
            sniff_buf = io.BytesIO()
            if encrypted:
                for chunk in decrypt_stream(f, key):
                    sniff_buf.write(chunk)
                    if sniff_buf.tell() >= _SNIFF_DECRYPTED_BYTES:
                        break
            else:
                sniff_buf.write(f.read(_SNIFF_DECRYPTED_BYTES))

        if sniff_buf.tell() == 0:
            raise MalformedDatasetException("The file is empty.")

        sniff_buf.seek(0)

        # Detect format from the decrypted sniff buffer via content
        # sniffing. Extension-based detection is not available here
        # because sniff_buf (io.BytesIO) has no filename, and the
        # encrypted temp_path ends in .enc, not the original extension.
        with timing.phase("validation_parsing") if timing else contextlib.nullcontext():
            fmt = FormatReader.detect(sniff_buf)
            header_df = _read_validation_header(temp_path, key, fmt, dataset_id, encrypted, sniff_buf)

        columns = header_df.columns
        logger.info(f"Dataset {dataset_id}: Validated {fmt.value} with columns {columns}")

        if standalone:
            # Two-phase pipeline: decrypt full file, write raw canonical Parquet.
            _update_task_status(task_id, TaskStatus.PROCESSING.value, progress=40, stage="converting")
            _check_memory_budget(file_size_mb, "upload", dataset_id)
            with timing.phase("output_artifact_generation") if timing else contextlib.nullcontext():
                canonical_path = _decrypt_and_write_raw_parquet(temp_path, key, dataset_id, fmt, encrypted)
            with timing.phase("result_persistence") if timing else contextlib.nullcontext():
                _set_dataset_uploaded(dataset_id, canonical_path, fmt.value)
            destroy_key_sync(encryption_token)
            _safe_remove(temp_path, dataset_id)

            with timing.phase("validation_parsing") if timing else contextlib.nullcontext():
                rich_columns = _extract_column_stats(canonical_path)

            if timing:
                with timing.phase("availability_for_download"):
                    if not os.path.exists(canonical_path):
                        raise FileNotFoundException(f"File not found at {canonical_path}")
                timing.finish("success")
            _update_task_status(
                task_id,
                TaskStatus.SUCCESS.value,
                result={"canonical_path": canonical_path, "columns": rich_columns, "original_format": fmt.value},
                progress=100,
                stage="complete",
                timing=timing.data if timing else None,
            )
            return {
                "status": "uploaded",
                "dataset_id": dataset_id,
                "canonical_path": canonical_path,
                "columns": rich_columns,
                "file_size_mb": file_size_mb,
                "format": fmt.value,
            }

        if timing:
            timing.data["queued_at"] = utc_now()
        _update_task_status(
            task_id,
            TaskStatus.PROCESSING.value,
            progress=25,
            stage="processing",
            timing=timing.data if timing else None,
        )

        return {
            "status": "validated",
            "dataset_id": dataset_id,
            "temp_path": temp_path,
            "encryption_token": encryption_token,
            "encrypted": encrypted,
            "columns": columns,
            "file_size_mb": file_size_mb,
            "format": fmt.value,
        }

    except FileNotFoundException as e:
        logger.error(f"Dataset {dataset_id}: {e!s}")
        if timing:
            timing.finish("failure")
        _update_task_status(
            task_id, TaskStatus.FAILURE.value, error_message=str(e), timing=timing.data if timing else None
        )
        _reset_dataset_on_failure(dataset_id)
        destroy_key_sync(encryption_token)
        _safe_remove(temp_path, dataset_id)
        raise

    except Exception as e:
        logger.error(f"Dataset {dataset_id}: Unexpected error during processing: {e!s}", exc_info=True)
        if timing:
            timing.finish("failure")
        _update_task_status(
            task_id, TaskStatus.FAILURE.value, error_message=str(e), timing=timing.data if timing else None
        )
        _reset_dataset_on_failure(dataset_id)
        destroy_key_sync(encryption_token)
        _safe_remove(temp_path, dataset_id)
        raise


@celery_app.task(bind=True, name="app.tasks.dataset.anonymize_and_persist")
def anonymize_and_persist_task(  # noqa: C901
    self,
    process_result: dict | None = None,
    dataset_id: int | None = None,
    columns: list[str] | None = None,
    method: str | None = None,
    params: dict | None = None,
    encryption_token: str | None = None,
    canonical_path: str | None = None,
    task_id: str | None = None,
):
    """
    Applies masking and persists the anonymized Parquet file.

    Two modes:
    - **Chained** (process_result set): decrypts from .enc, anonymizes, writes
      Parquet. The finally block destroys the key and removes the .enc.
    - **Standalone** (canonical_path set): reads the raw Parquet from
      canonical_path, anonymizes in memory, writes a new anonymized Parquet.
    """
    if canonical_path:
        _run_standalone_anonymization(self, canonical_path, dataset_id, columns, method, params, task_id)
        return

    # ── Chained mode ───────────────────────────────────────────────
    temp_path = process_result["temp_path"]
    timing = _job_timing(task_id, dataset_id)
    logger.info(f"Started anonymization of dataset {dataset_id} using method '{method}' on columns {columns}")

    _update_task_status(task_id, TaskStatus.PROCESSING.value, progress=40, stage="anonymizing")

    output_path = None

    try:
        self.update_state(
            state="PROGRESS",
            meta={
                "stage": "anonymizing",
                "dataset_id": dataset_id,
                "method": method,
                "columns": columns,
            },
        )

        config = MaskingConfig(method=method, params=params)
        strategy_cls = MaskingRegistry.get(config.method)

        is_dataset_level = issubclass(strategy_cls, DatasetMaskingStrategy)
        is_streamable_dataset = issubclass(strategy_cls, StreamableDatasetMaskingStrategy)
        file_size_mb = process_result.get("file_size_mb", 0)
        fmt = Format(process_result["format"])

        if is_dataset_level and not is_streamable_dataset:
            _check_memory_budget(file_size_mb, method, dataset_id)

        is_large = file_size_mb >= settings.LARGE_DATASET_THRESHOLD_MB

        encrypted = process_result.get("encrypted", True)
        key = get_key_sync(encryption_token) if encrypted else None

        estimated_total = max(1, int(file_size_mb * 1024 * 1024 / 200 / settings.STREAM_BATCH_SIZE))

        def make_reporter():
            batch = [0]

            def report(count):
                batch[0] = count
                pct = 40 + min(50, int(50 * count / estimated_total))
                _update_task_status(task_id, TaskStatus.PROCESSING.value, progress=pct, stage="anonymizing")

            return report

        if is_large and is_streamable_dataset:
            logger.info(f"Dataset {dataset_id}: Using two-pass streaming masking ({file_size_mb:.2f}MB)")
            output_path = _apply_dataset_streaming(
                temp_path, key, columns, config, dataset_id, fmt, encrypted, reporter=make_reporter(), timing=timing
            )
        elif is_large and not is_dataset_level:
            logger.info(f"Dataset {dataset_id}: Using streaming masking ({file_size_mb:.2f}MB)")
            output_path = _apply_masking_streaming(
                temp_path, key, columns, config, dataset_id, fmt, encrypted, reporter=make_reporter(), timing=timing
            )
        else:
            with (
                timing.phase("validation_parsing") if timing else contextlib.nullcontext(),
                _open_decrypted_source(temp_path, key, fmt, dataset_id, encrypted) as reader,
            ):
                df = FormatReaderAdapter.read(reader, fmt, dataset_id)

            if is_dataset_level:
                strategy = strategy_cls(**config.params)
                output_path = _apply_masking_eager(df, columns, strategy, timing=timing)
            else:
                output_path = _apply_masking_columnwise(df, columns, config, timing=timing)

        logger.info(f"Dataset {dataset_id}: Anonymized file written to {output_path}")

        _update_task_status(task_id, TaskStatus.PROCESSING.value, progress=90, stage="saving")

        with timing.phase("result_persistence") if timing else contextlib.nullcontext():
            _update_canonical_path_and_algorithm(dataset_id, output_path, algorithm=method, original_format=fmt.value)
        if timing:
            with timing.phase("availability_for_download"):
                if not os.path.exists(output_path):
                    raise FileNotFoundException(f"File not found at {output_path}")
            timing.finish("success")

        logger.info(f"Dataset {dataset_id}: canonical_path updated in database")

        result = {
            "status": "completed",
            "dataset_id": dataset_id,
            "output_path": output_path,
            "method": method,
            "columns": columns,
            "original_format": fmt.value,
        }
        _update_task_status(
            task_id,
            TaskStatus.SUCCESS.value,
            result=result,
            progress=100,
            stage="complete",
            timing=timing.data if timing else None,
        )

    except ColumnsNotFoundException as e:
        logger.error(f"Dataset {dataset_id}: Columns not found {e!s}")
        if timing:
            timing.finish("failure")
        _update_task_status(
            task_id, TaskStatus.FAILURE.value, error_message=str(e), timing=timing.data if timing else None
        )
        _reset_dataset_on_failure(dataset_id)
        _safe_remove(output_path, dataset_id)
        raise

    except Exception as e:
        logger.error(f"Dataset {dataset_id}: Unexpected error during anonymization: {e!s}", exc_info=True)
        if timing:
            timing.finish("failure")
        _update_task_status(
            task_id, TaskStatus.FAILURE.value, error_message=str(e), timing=timing.data if timing else None
        )
        _reset_dataset_on_failure(dataset_id)
        _safe_remove(output_path, dataset_id)
        raise

    finally:
        destroy_key_sync(encryption_token)
        _safe_remove(temp_path, dataset_id)

    generate_certificate_for_dataset(dataset_id)

    return result


# ── Standalone anonymization (two-phase pipeline) ────────────────────


def _run_standalone_anonymization(
    self,
    canonical_path: str,
    dataset_id: int,
    columns: list[str],
    method: str,
    params: dict,
    task_id: str | None,
) -> None:
    """Read raw Parquet, apply masking, write anonymized Parquet.

    Called when anonymize_and_persist_task runs standalone (not chained).
    """
    logger.info(f"Started standalone anonymization of dataset {dataset_id} using '{method}'")
    timing = _job_timing(task_id, dataset_id)
    _update_task_status(task_id, TaskStatus.PROCESSING.value, progress=10, stage="anonymizing")

    output_path = None

    try:
        self.update_state(
            state="PROGRESS",
            meta={"stage": "anonymizing", "dataset_id": dataset_id, "method": method, "columns": columns},
        )

        if not os.path.exists(canonical_path):
            raise FileNotFoundException(f"Canonical file not found at {canonical_path}")

        config = MaskingConfig(method=method, params=params)
        strategy_cls = MaskingRegistry.get(config.method)
        is_dataset_level = issubclass(strategy_cls, DatasetMaskingStrategy)

        file_size_mb = os.path.getsize(canonical_path) / (1024 * 1024)
        if is_dataset_level and not issubclass(strategy_cls, StreamableDatasetMaskingStrategy):
            _check_memory_budget(file_size_mb, method, dataset_id)

        with timing.phase("validation_parsing") if timing else contextlib.nullcontext():
            df = pl.read_parquet(canonical_path)
        _update_task_status(task_id, TaskStatus.PROCESSING.value, progress=40, stage="anonymizing")

        if is_dataset_level:
            strategy = strategy_cls(**config.params)
            output_path = _apply_masking_eager(df, columns, strategy, timing=timing)
        else:
            output_path = _apply_masking_columnwise(df, columns, config, timing=timing)

        _update_task_status(task_id, TaskStatus.PROCESSING.value, progress=90, stage="saving")
        with timing.phase("result_persistence") if timing else contextlib.nullcontext():
            _update_canonical_path_and_algorithm(dataset_id, output_path, algorithm=method)
        if timing:
            with timing.phase("availability_for_download"):
                if not os.path.exists(output_path):
                    raise FileNotFoundException(f"File not found at {output_path}")
            timing.finish("success")

        logger.info(f"Dataset {dataset_id}: Standalone anonymization complete → {output_path}")
        _update_task_status(
            task_id,
            TaskStatus.SUCCESS.value,
            result={
                "status": "completed",
                "dataset_id": dataset_id,
                "output_path": output_path,
                "method": method,
                "columns": columns,
            },
            progress=100,
            stage="complete",
            timing=timing.data if timing else None,
        )

        generate_certificate_for_dataset(dataset_id)

    except ColumnsNotFoundException as e:
        logger.error(f"Dataset {dataset_id}: Columns not found {e!s}")
        if timing:
            timing.finish("failure")
        _update_task_status(
            task_id, TaskStatus.FAILURE.value, error_message=str(e), timing=timing.data if timing else None
        )
        _reset_dataset_on_failure(dataset_id)
        _safe_remove(output_path, dataset_id)
        raise
    except Exception as e:
        logger.error(f"Dataset {dataset_id}: Unexpected error during standalone anonymization: {e!s}", exc_info=True)
        if timing:
            timing.finish("failure")
        _update_task_status(
            task_id, TaskStatus.FAILURE.value, error_message=str(e), timing=timing.data if timing else None
        )
        _reset_dataset_on_failure(dataset_id)
        _safe_remove(output_path, dataset_id)
        raise


def _decrypt_and_write_raw_parquet(
    temp_path: str, key: bytes | None, dataset_id: int, fmt: Format, encrypted: bool
) -> str:
    """Read an encrypted or benchmark-plaintext upload and write raw Parquet."""
    with _open_decrypted_source(temp_path, key, fmt, dataset_id, encrypted) as reader:
        df = FormatReaderAdapter.read(reader, fmt, dataset_id)

    canonical_path = _build_output_path("canonical")
    df.write_parquet(canonical_path)
    logger.info(f"Dataset {dataset_id}: Raw canonical Parquet written to {canonical_path}")
    return canonical_path


def _set_dataset_uploaded(dataset_id: int, canonical_path: str, original_format: str) -> None:
    with SyncSessionLocal() as db:
        dataset = db.get(Dataset, dataset_id)
        if dataset:
            dataset.canonical_path = canonical_path
            dataset.original_format = original_format
            dataset.status = DatasetStatus.UPLOADED
            db.commit()
        else:
            logger.warning(f"Dataset {dataset_id} not found for UPLOADED status update.")


# ── FormatReader integration ──────────────────────────────────────────

# Per-format options for the full (non-sniff) read, applied on top of
# whatever the caller passes explicitly. CSV needs all-Utf8 forced so small
# (eager) files match the streaming path's schema -- without this Polars
# infers types and drops leading zeros (e.g. zip code "00501" -> 501).
# Parquet already carries its own typed schema, so no override applies there.
_FULL_READ_OPTIONS: dict[Format, dict] = {
    Format.CSV: {"infer_schema_length": 0},
}


class FormatReaderAdapter:
    """Thin adapter: reads a Polars DataFrame from a decrypted stream using
    the registered FormatReader for ``fmt``, catching reader errors as
    domain exceptions.

    Kept separate from the FormatReader implementations because it adds the
    error translation and per-format read options the task layer needs.
    ``fmt`` must be the format already detected for this upload (see
    ``FormatReader.detect()`` in ``process_dataset_task``) -- never hardcode
    a format here. A file read as the wrong format doesn't reliably raise:
    it can silently parse as empty/garbage instead of failing loudly.
    """

    @staticmethod
    def read(reader, fmt: Format, dataset_id: int, **options) -> pl.DataFrame:
        try:
            return FormatRegistry.get_reader(fmt).read(reader, **_FULL_READ_OPTIONS.get(fmt, {}), **options)
        except MalformedDatasetException:
            raise
        except Exception as e:
            logger.error(f"Dataset {dataset_id}: Malformed file rejected: {e!s}")
            raise MalformedDatasetException(
                "The file is not a valid, consistent tabular file. "
                "Please re-export with a fixed schema (same columns and order on every row)."
            ) from e

    @staticmethod
    def read_batches(reader, fmt: Format, dataset_id: int, **options):
        """Streaming variant: delegates to the registered reader's
        read_batches with the same error translation as :meth:`read`."""
        try:
            yield from FormatRegistry.get_reader(fmt).read_batches(reader, **_FULL_READ_OPTIONS.get(fmt, {}), **options)
        except MalformedDatasetException:
            raise
        except Exception as e:
            logger.error(f"Dataset {dataset_id}: Malformed file rejected: {e!s}")
            raise MalformedDatasetException(
                "The file is not a valid, consistent tabular file. "
                "Please re-export with a fixed schema (same columns and order on every row)."
            ) from e


# ── Memory guard ─────────────────────────────────────────────────────


def _check_memory_budget(file_size_mb: float, method: str, dataset_id: int) -> None:
    estimated_df_mb = file_size_mb * 5
    if estimated_df_mb > settings.POLARS_MAX_MEMORY_MB:
        raise DatasetValidationException(
            f"Dataset {dataset_id} ({file_size_mb:.1f} MB) is too large for the "
            f"'{method}' method, which loads the full dataset into memory "
            f"(~{estimated_df_mb:.0f} MB estimated). "
            f"Use a streaming-compatible method (e.g. differential_privacy) "
            f"or reduce the file size below ~{settings.POLARS_MAX_MEMORY_MB // 5} MB."
        )


@contextlib.contextmanager
def _open_decrypted_source(temp_path: str, key: bytes | None, fmt: Format, dataset_id: int, encrypted: bool = True):
    """
    Yields a file-like object over the decrypted plaintext, ready for
    FormatReaderAdapter to consume.

    Formats whose reader doesn't need random access (FormatReader
    .requires_seekable_source is False -- e.g. CSV, parseable in a single
    forward pass) get a lightweight, non-seekable decrypting stream:
    plaintext is never fully materialized, matching DecryptedReader's whole
    reason to exist.

    Formats that DO need random access (e.g. Parquet: footer at EOF,
    per-row-group offsets) can't be read from that stream at all --
    DecryptedReader is forward-only. Worse, handing it one anyway doesn't
    fail: Polars silently buffers the entire source into memory before
    parsing (verified directly against a non-seekable stream; not
    documented, promised behavior worth depending on). Spooling the
    plaintext to a temp file to get real seekability isn't an option either
    -- plaintext must never touch disk (see DecryptedReader's docstring).
    So for these formats, the plaintext is decrypted straight into an
    in-memory BytesIO instead: explicit and memory-guarded via
    _check_memory_budget, rather than an accidental, unguarded buffer
    hidden inside Polars.
    """
    if not encrypted:
        with open(temp_path, "rb") as source:
            yield source
        return

    if not FormatRegistry.get_reader(fmt).requires_seekable_source:
        with open(temp_path, "rb") as f:
            yield io.BufferedReader(DecryptedReader(decrypt_stream(f, key)))
        return

    file_size_mb = os.path.getsize(temp_path) / (1024 * 1024)
    _check_memory_budget(file_size_mb, "upload", dataset_id)

    buffer = io.BytesIO()
    with open(temp_path, "rb") as f:
        for chunk in decrypt_stream(f, key):
            buffer.write(chunk)
    buffer.seek(0)
    yield buffer


# ── Streaming masking ─────────────────────────────────────────────────


def _apply_masking_streaming(
    temp_path: str,
    key: bytes | None,
    columns: list[str],
    config: MaskingConfig,
    dataset_id: int,
    fmt: Format,
    encrypted: bool = True,
    reporter: "callable | None" = None,
    timing: JobTiming | None = None,
) -> str:
    """Column-level strategy, streamed batch-by-batch → Parquet output.

    Decoding, masking and writing are all genuinely bounded to one batch at
    a time regardless of format (verified directly: RSS stays flat across
    batches even for a dataset that would need hundreds of MB if fully
    decoded at once). The one exception is the *encrypted source* itself for
    formats with FormatReader.requires_seekable_source=True (currently just
    Parquet): _open_decrypted_source holds the whole compressed upload in
    memory for the duration, since DecryptedReader can't offer the random
    access such formats need. That's bounded and guarded by
    _check_memory_budget, not unlimited, but it does mean "only one batch in
    memory" isn't literally true end-to-end for those formats -- only for
    the actual decode/mask/write work.
    """
    strategy_cls = MaskingRegistry.get(config.method)
    strategy: MaskingStrategy = strategy_cls(**config.params)

    batches = _iter_decrypted_batches(temp_path, key, columns, dataset_id, fmt, encrypted, normalize_nulls=False)
    return _stream_masked_batches_to_parquet(
        batches,
        lambda batch_df: batch_df.with_columns([strategy.apply_expr(pl.col(col)).alias(col) for col in columns]),
        reporter=reporter,
        timing=timing,
    )


def _stream_masked_batches_to_parquet(  # noqa: C901
    batches, transform, reporter: "callable | None" = None, timing: JobTiming | None = None
) -> str:
    """
    Consumes a (header, batch_df) generator, applies ``transform`` to each
    data batch, and streams the result to a fresh anonymized Parquet file
    via pyarrow.ParquetWriter.

    Shared writer for every streaming path (column-level and the differential
    privacy two-pass). Handles the header-only file (writes an empty Parquet
    carrying just the schema) and the fully empty file (raises), and never holds
    more than one batch in memory.
    """
    iterator = iter(_timed_batches(batches, timing) if timing else batches)
    try:
        first = next(iterator)
    except StopIteration:
        raise MalformedDatasetException("The file is empty.") from None

    header = first[0]
    output_path = _build_output_path("anonymized")
    batch_count = 0
    writer = None
    try:
        for _, batch_df in itertools.chain([first], iterator):
            if batch_df is None:
                continue
            with timing.phase("anonymization") if timing else contextlib.nullcontext():
                transformed = transform(batch_df)
            table = transformed.to_arrow()
            with timing.phase("output_artifact_generation") if timing else contextlib.nullcontext():
                if writer is None:
                    writer = pq.ParquetWriter(output_path, table.schema)
                writer.write_table(table)
            batch_count += 1
            if reporter:
                reporter(batch_count)

        if writer is None:
            # Header-only: write empty Parquet with the schema.
            schema = pa.schema({name: pa.utf8() for name in header})
            with timing.phase("output_artifact_generation") if timing else contextlib.nullcontext():
                writer = pq.ParquetWriter(output_path, schema)
                writer.write_table(pa.table({name: [] for name in header}, schema=schema))
    except Exception:
        if writer is not None:
            writer.close()
            writer = None
        with contextlib.suppress(OSError):
            os.remove(output_path)
        raise
    finally:
        if writer is not None:
            with timing.phase("output_artifact_generation") if timing else contextlib.nullcontext():
                writer.close()

    if not os.path.exists(output_path):
        raise FileNotFoundException(f"Failed to create output file at {output_path}")

    return output_path


def _timed_batches(batches, timing: JobTiming):
    """Attribute batch decoding to parsing, separately from transformation."""
    iterator = iter(batches)
    while True:
        start = utc_now()
        tick = time.perf_counter_ns()
        try:
            batch = next(iterator)
        except StopIteration:
            return
        except Exception:
            timing.record(
                "validation_parsing", start, utc_now(), (time.perf_counter_ns() - tick) / 1_000_000, "failure"
            )
            raise
        timing.record("validation_parsing", start, utc_now(), (time.perf_counter_ns() - tick) / 1_000_000)
        yield batch


# ── Decrypted batch iterator ─────────────────────────────────────────
# ponytail: the registered FormatReader's read_batches() handles non-seekable
# sources via csv.reader (for CSV) or the format's own streaming path, so
# _iter_decrypted_batches delegates to FormatReaderAdapter instead of using
# csv.reader directly. The adapter adds error translation. Column validation
# and null normalization stay here (task-layer business logic, not format
# concerns).


def _normalize_empty_string_values(batch_df: pl.DataFrame, columns: list[str]) -> pl.DataFrame:
    """Map empty strings to null without coercing typed columns."""
    string_columns = [column for column in columns if batch_df.schema.get(column) == pl.String]
    if not string_columns:
        return batch_df

    return batch_df.with_columns(
        [
            pl.when(pl.col(column) == "")
            .then(pl.lit(None, dtype=pl.String))
            .otherwise(pl.col(column))
            .alias(column)
            for column in string_columns
        ]
    )


def _iter_decrypted_batches(
    temp_path: str,
    key: bytes | None,
    columns: list[str],
    dataset_id: int,
    fmt: Format,
    encrypted: bool = True,
    *,
    normalize_nulls: bool = True,
):
    """
    Streams the decrypted upload through the registered FormatReader for
    ``fmt``, yielding (header, batch_df) pairs of at most
    settings.STREAM_BATCH_SIZE rows.

    When normalize_nulls is true (the default, used by the dataset-level
    two-pass path), empty strings in target text columns are mapped to null.
    Column-level masking passes
    normalize_nulls=False to keep empty fields as "", matching that path's
    behaviour.

    Plaintext never touches disk: decryption stays in memory. See
    _open_decrypted_source for what "in memory" costs for formats that need
    a seekable source -- it's the whole compressed upload, not one batch.
    """
    norm_cols = columns if normalize_nulls else []
    with _open_decrypted_source(temp_path, key, fmt, dataset_id, encrypted) as reader:
        batches = FormatReaderAdapter.read_batches(reader, fmt, dataset_id)

        first = True
        header = None
        yielded = False
        for batch_df in batches:
            if first:
                header = batch_df.columns
                _validate_columns(header, columns)
                first = False
            if norm_cols:
                batch_df = _normalize_empty_string_values(batch_df, norm_cols)
            yield header, batch_df
            yielded = True

        if not yielded:
            yield header, None


# ── Two-pass dataset streaming ───────────────────────────────────────


def _apply_dataset_streaming(
    temp_path: str,
    key: bytes | None,
    columns: list[str],
    config: MaskingConfig,
    dataset_id: int,
    fmt: Format,
    encrypted: bool = True,
    reporter: "callable | None" = None,
    timing: JobTiming | None = None,
) -> str:
    """
    Two-pass streaming for a StreamableDatasetMaskingStrategy (differential
    privacy). Pass 1 streams the file to gather global per-column statistics;
    pass 2 streams it again, perturbing each batch with those stats and appending
    it to the Parquet output.

    Decoding, stats accumulation and masking are bounded to one batch at a
    time regardless of format (see _apply_masking_streaming for how this was
    verified). The same caveat applies here too, doubled: for formats with
    FormatReader.requires_seekable_source=True (currently just Parquet),
    _iter_decrypted_batches re-decrypts and re-buffers the whole compressed
    upload into memory once per pass -- twice total -- since
    _open_decrypted_source can't reuse a stream across two separate
    generator calls. Bounded and memory-guarded each time, but not free.
    """
    strategy_cls = MaskingRegistry.get(config.method)
    strategy: StreamableDatasetMaskingStrategy = strategy_cls(**config.params)

    accumulator = strategy.new_stats_accumulator(columns)
    header = None
    batches = _iter_decrypted_batches(temp_path, key, columns, dataset_id, fmt, encrypted)
    for hdr, batch_df in _timed_batches(batches, timing) if timing else batches:
        header = hdr
        if batch_df is not None:
            with timing.phase("anonymization") if timing else contextlib.nullcontext():
                strategy.update_stats(accumulator, batch_df, columns)

    if header is None:
        raise MalformedDatasetException("The file is empty.")

    with timing.phase("anonymization") if timing else contextlib.nullcontext():
        stats = strategy.finalize_stats(accumulator)

    return _stream_masked_batches_to_parquet(
        _iter_decrypted_batches(temp_path, key, columns, dataset_id, fmt, encrypted),
        lambda batch_df: strategy.apply_with_stats(batch_df, columns, stats),
        reporter=reporter,
        timing=timing,
    )


# ── Eager (in-memory) masking ────────────────────────────────────────


def _apply_masking_columnwise(
    df: pl.DataFrame, columns: list[str], config: MaskingConfig, timing: JobTiming | None = None
) -> str:
    """Applies a column-level masking strategy to an in-memory DataFrame, writes Parquet."""
    _validate_columns(df.columns, columns)

    strategy_cls = MaskingRegistry.get(config.method)
    strategy: MaskingStrategy = strategy_cls(**config.params)

    with timing.phase("anonymization") if timing else contextlib.nullcontext():
        lf = df.lazy().with_columns([strategy.apply_expr(pl.col(col)).alias(col) for col in columns])
        result = lf.collect()

    output_path = _build_output_path("anonymized")
    with timing.phase("output_artifact_generation") if timing else contextlib.nullcontext():
        result.write_parquet(output_path)

    if not os.path.exists(output_path):
        raise FileNotFoundException(f"Failed to create output file at {output_path}")

    return output_path


def _apply_masking_eager(
    df: pl.DataFrame, columns: list[str], strategy: DatasetMaskingStrategy, timing: JobTiming | None = None
) -> str:
    """Applies a dataset-level DatasetMaskingStrategy to a full in-memory DataFrame, writes Parquet."""
    _validate_columns(df.columns, columns)

    with timing.phase("anonymization") if timing else contextlib.nullcontext():
        df = strategy.apply_dataframe(df, columns)

    output_path = _build_output_path("anonymized")
    with timing.phase("output_artifact_generation") if timing else contextlib.nullcontext():
        df.write_parquet(output_path)
    return output_path


# ── Helpers ──────────────────────────────────────────────────────────


def _build_output_path(label: str) -> str:
    processed_dir = settings.PROCESSED_DIR
    processed_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{label}_anonymized_{uuid.uuid4().hex[:8]}.parquet"
    return str(processed_dir / filename)


def _validate_columns(available: list[str], requested: list[str]) -> None:
    missing = [c for c in requested if c not in available]
    if missing:
        raise ColumnsNotFoundException(missing)


def _update_canonical_path_and_algorithm(
    dataset_id: int,
    new_canonical_path: str,
    algorithm: str | None = None,
    original_format: str | None = None,
) -> None:
    """
    ``original_format`` is only passed by the chained (one-shot) flow, which
    never had an earlier UPLOADED checkpoint to record it at -- see
    process_dataset_task/_set_dataset_uploaded for that. Standalone
    anonymization of an already-UPLOADED dataset must leave it alone (its
    original_format was already recorded at upload time), which is why the
    default here is None: only overwrite the column when the caller
    explicitly has a freshly-detected format to record.
    """
    with SyncSessionLocal() as db:
        dataset = db.get(Dataset, dataset_id)
        if dataset:
            old_canonical_path = dataset.canonical_path

            if old_canonical_path and old_canonical_path != new_canonical_path:
                try:
                    if os.path.exists(old_canonical_path):
                        os.remove(old_canonical_path)
                        logger.info(f"Dataset {dataset_id}: Old file removed: {old_canonical_path}")
                except OSError as e:
                    logger.warning(f"Dataset {dataset_id}: Could not remove old file {old_canonical_path}: {e}")

            dataset.canonical_path = new_canonical_path
            dataset.anonymization_algorithm = algorithm
            if original_format is not None:
                dataset.original_format = original_format
            dataset.status = DatasetStatus.PROCESSED
            db.commit()
        else:
            logger.warning(f"Dataset {dataset_id} not found for path update.")


def _reset_dataset_on_failure(dataset_id: int) -> None:
    from app.models.dataset import Dataset

    try:
        with SyncSessionLocal() as db:
            dataset = db.execute(select(Dataset).where(Dataset.id == dataset_id)).scalar_one_or_none()
            if dataset:
                # Two-phase pipeline: a failed anonymization (step 2) must not force a
                # re-upload. If the raw canonical Parquet from step 1 is still on disk,
                # keep UPLOADED so the user can retry anonymization; only fall back to
                # METADATA_ONLY when no file remains (e.g. step 1 upload itself failed).
                if dataset.canonical_path and os.path.exists(dataset.canonical_path):
                    dataset.status = DatasetStatus.UPLOADED.value
                else:
                    dataset.status = DatasetStatus.METADATA_ONLY.value
                db.commit()
                logger.info(f"Dataset {dataset_id}: status reset on task failure")
    except Exception as e:
        logger.warning(f"Failed to reset dataset {dataset_id} status: {e}")


def _update_task_status(
    task_id: str | None,
    status: str,
    error_message: str | None = None,
    result: dict | None = None,
    progress: int | None = None,
    stage: str | None = None,
    timing: dict | None = None,
) -> None:
    if not task_id:
        return
    try:
        logger.info(f"Updating task {task_id} status={status} progress={progress} stage={stage}")
        with SyncSessionLocal() as db:
            task = db.execute(select(BackgroundTask).where(BackgroundTask.task_id == task_id)).scalar_one_or_none()
            if task is None:
                logger.warning(f"BackgroundTask {task_id} not found for status update")
                return

            task.status = status
            if error_message is not None:
                task.error_message = error_message
            meta = dict(task.meta_data or {})
            if result is not None:
                meta["result"] = result
            if progress is not None:
                meta["progress"] = progress
            if stage is not None:
                meta["stage"] = stage
            if timing is not None:
                meta["timing"] = timing
            task.meta_data = meta
            db.commit()
    except Exception as e:
        logger.warning(f"Failed to update BackgroundTask {task_id} status to {status}: {e}")


def _safe_remove(path: str | None, dataset_id: int) -> None:
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
            logger.info(f"Dataset {dataset_id}: File removed {path}")
    except OSError as e:
        logger.warning(f"Dataset {dataset_id}: Failed to remove file {path}: {e}")


def _extract_column_stats(canonical_path: str) -> list[dict]:
    """
    Extrai as estatísticas reais das colunas de um arquivo Parquet
    para o formato exigido pelo contrato ColumnSchema do front-end.
    """
    lazy_df = pl.scan_parquet(canonical_path)
    schema = lazy_df.collect_schema()

    # A Parquet with no columns produces zero aggregation expressions; select([])
    # then yields 0 rows and .row(0) raises IndexError. Return early instead.
    if len(schema) == 0:
        logger.warning(f"Dataset {canonical_path}: canonical file has no columns; returning empty stats.")
        return []

    all_aggs = []
    for col_name, dtype in schema.items():
        is_numeric = str(dtype) in ("Int64", "Float64", "Int32", "Float32")
        col = pl.col(col_name)
        all_aggs.extend(
            [
                col.null_count().alias(f"{col_name}__null_count"),
                col.n_unique().alias(f"{col_name}__unique"),
            ]
        )
        if is_numeric:
            all_aggs.extend(
                [
                    col.min().alias(f"{col_name}__min"),
                    col.max().alias(f"{col_name}__max"),
                ]
            )

    stats_row = lazy_df.select(all_aggs).collect().row(0, named=True)

    rich_columns = []
    for col_name, dtype in schema.items():
        is_numeric = str(dtype) in ("Int64", "Float64", "Int32", "Float32")
        rich_columns.append(
            {
                "name": col_name,
                "dtype": str(dtype),
                "null_count": stats_row[f"{col_name}__null_count"],
                "unique_count": stats_row[f"{col_name}__unique"],
                "min_value": float(stats_row[f"{col_name}__min"])
                if is_numeric and stats_row[f"{col_name}__min"] is not None
                else None,
                "max_value": float(stats_row[f"{col_name}__max"])
                if is_numeric and stats_row[f"{col_name}__max"] is not None
                else None,
            }
        )

    return rich_columns
