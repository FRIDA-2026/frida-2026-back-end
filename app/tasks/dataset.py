import csv
import io
import itertools
import polars as pl
import os
import logging
import uuid

from app.core.celery_app import celery_app
from app.core.exceptions import (
    FileNotFoundException,
    ColumnsNotFoundException,
    MalformedDatasetException,
    DatasetValidationException,
)
from app.schemas.anonymization import MaskingConfig
from app.services.strategies.base import (
    MaskingRegistry,
    MaskingStrategy,
    DatasetMaskingStrategy,
    StreamableDatasetMaskingStrategy,
)
from app.services.strategies import (
    proportional,
    structure_aware,
    k_anonymity,
    differential_privacy,
)
from app.core.database import SyncSessionLocal
from app.core.config import settings
from app.core.encryption import (
    get_key_sync,
    destroy_key_sync,
    decrypt_stream,
    DecryptedReader,
)
from app.models.dataset import Dataset, DatasetStatus
from app.models.background_task import BackgroundTask, TaskStatus
from app.tasks.certificate import generate_certificate_for_dataset
from sqlalchemy import select

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="app.tasks.dataset.process_csv")
def process_dataset_task(
    self,
    dataset_id: int,
    file_path: str,
    encryption_token: str,
    task_id: str | None = None,
):
    """
    Validates an encrypted CSV dataset without fully decrypting it.
    Decrypts in memory only — plaintext never touches disk.

    Only the header is decrypted/parsed here (the key works and the file is a
    valid CSV). The full decryption happens once, in anonymize_and_persist_task,
    to avoid paying the decrypt cost twice.
    """
    logger.info(f"Started processing dataset {dataset_id} from {file_path}")

    try:
        _update_task_status(
            task_id, TaskStatus.PROCESSING.value, progress=5, stage="validating"
        )

        if not os.path.exists(file_path):
            raise FileNotFoundException(f"File not found at {file_path}")

        file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
        logger.info(f"Dataset {dataset_id}: File size {file_size_mb:.2f}MB")

        self.update_state(
            state="PROGRESS",
            meta={"stage": "validating", "dataset_id": dataset_id},
        )

        # Read just the header + first row: validates the key and that the file
        # is parseable as CSV. n_rows=1 stops the reader early, so the generator
        # only pulls the first chunk(s) instead of the whole file.
        key = get_key_sync(encryption_token)
        with open(file_path, "rb") as f:
            reader = io.BufferedReader(DecryptedReader(decrypt_stream(f, key)))
            header_df = _read_csv_strict(reader, dataset_id, n_rows=1)

        columns = header_df.columns
        logger.info(f"Dataset {dataset_id}: Validated CSV with columns {columns}")

        _update_task_status(
            task_id, TaskStatus.PROCESSING.value, progress=25, stage="processing"
        )

        return {
            "status": "validated",
            "dataset_id": dataset_id,
            "file_path": file_path,
            "encryption_token": encryption_token,  # pass the token on to the next task
            "columns": columns,
            "file_size_mb": file_size_mb,
        }

    except FileNotFoundException as e:
        logger.error(f"Dataset {dataset_id}: {str(e)}")
        _update_task_status(task_id, TaskStatus.FAILURE.value, error_message=str(e))
        _reset_dataset_on_failure(dataset_id)
        destroy_key_sync(encryption_token)
        _safe_remove(file_path, dataset_id)
        raise

    except Exception as e:
        logger.error(
            f"Dataset {dataset_id}: Unexpected error during processing: {str(e)}",
            exc_info=True,
        )
        _update_task_status(task_id, TaskStatus.FAILURE.value, error_message=str(e))
        _reset_dataset_on_failure(dataset_id)
        destroy_key_sync(encryption_token)
        _safe_remove(file_path, dataset_id)
        raise


@celery_app.task(bind=True, name="app.tasks.dataset.anonymize_and_persist")
def anonymize_and_persist_task(
    self,
    process_result: dict,
    dataset_id: int,
    columns: list[str],
    method: str,
    params: dict,
    encryption_token: str,
    task_id: str | None = None,
):
    """
    Second step of the anonymization chain.
    Decrypts in memory, applies masking, persists anonymized file.
    Destroys encryption key and removes .enc file in finally.
    """
    file_path = process_result["file_path"]
    logger.info(
        f"Started anonymization of dataset {dataset_id} using method '{method}' on columns {columns}"
    )

    _update_task_status(
        task_id, TaskStatus.PROCESSING.value, progress=40, stage="anonymizing"
    )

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

        # Strategy capabilities decide how a large file is processed:
        #   - Column-level strategies are row-independent -> stream one pass.
        #   - Streamable dataset-level strategies (differential privacy) need
        #     global stats but nothing more, so they stream in two passes.
        #   - Plain dataset-level strategies (k-anonymity) need the whole dataset
        #     jointly in memory and cannot be streamed.
        is_dataset_level = issubclass(strategy_cls, DatasetMaskingStrategy)
        is_streamable_dataset = issubclass(
            strategy_cls, StreamableDatasetMaskingStrategy
        )
        file_size_mb = process_result.get("file_size_mb", 0)
        # Pre-flight memory guard: non-streamable dataset-level strategies
        # (k-anonymity) load the full DataFrame. Skip streamable strategies
        # (differential privacy) — they never hold the full file in memory.
        if is_dataset_level and not is_streamable_dataset:
            _check_memory_budget(file_size_mb, method, dataset_id)

        is_large = file_size_mb >= settings.LARGE_DATASET_THRESHOLD_MB

        key = get_key_sync(encryption_token)

        # Progress reporter: interpolates 40→90% based on batch count.
        # Estimate batches from file size (~200 bytes/row, STREAM_BATCH_SIZE rows/batch).
        estimated_total = max(
            1, int(file_size_mb * 1024 * 1024 / 200 / settings.STREAM_BATCH_SIZE)
        )

        def make_reporter():
            batch = [0]

            def report(count):
                batch[0] = count
                pct = 40 + min(50, int(50 * count / estimated_total))
                _update_task_status(
                    task_id,
                    TaskStatus.PROCESSING.value,
                    progress=pct,
                    stage="anonymizing",
                )

            return report

        if is_large and is_streamable_dataset:
            logger.info(
                f"Dataset {dataset_id}: Using two-pass streaming masking ({file_size_mb:.2f}MB)"
            )
            output_path = _apply_dataset_streaming(
                file_path, key, columns, config, dataset_id, reporter=make_reporter()
            )
        elif is_large and not is_dataset_level:
            logger.info(
                f"Dataset {dataset_id}: Using streaming masking ({file_size_mb:.2f}MB)"
            )
            output_path = _apply_masking_streaming(
                file_path, key, columns, config, dataset_id, reporter=make_reporter()
            )
        else:
            # Single full decryption, streamed straight into Polars via the
            # file-like reader.
            with open(file_path, "rb") as f:
                reader = io.BufferedReader(DecryptedReader(decrypt_stream(f, key)))
                df = _read_csv_strict(reader, dataset_id)

            if is_dataset_level:
                strategy = strategy_cls(**config.params)
                output_path = _apply_masking_eager(df, columns, strategy)
            else:
                output_path = _apply_masking_columnwise(df, columns, config)

        logger.info(f"Dataset {dataset_id}: Anonymized file written to {output_path}")

        _update_task_status(
            task_id, TaskStatus.PROCESSING.value, progress=90, stage="saving"
        )

        _update_dataset_file_path_and_algorithm(
            dataset_id, output_path, algorithm=method
        )

        logger.info(f"Dataset {dataset_id}: file_path updated in database")

        result = {
            "status": "completed",
            "dataset_id": dataset_id,
            "output_path": output_path,
            "method": method,
            "columns": columns,
        }
        _update_task_status(
            task_id,
            TaskStatus.SUCCESS.value,
            result=result,
            progress=100,
            stage="complete",
        )

    except ColumnsNotFoundException as e:
        logger.error(f"Dataset {dataset_id}: Columns not found {str(e)}")
        _update_task_status(task_id, TaskStatus.FAILURE.value, error_message=str(e))
        _reset_dataset_on_failure(dataset_id)
        _safe_remove(output_path, dataset_id)
        raise

    except Exception as e:
        logger.error(
            f"Dataset {dataset_id}: Unexpected error during anonymization: {str(e)}",
            exc_info=True,
        )
        _update_task_status(task_id, TaskStatus.FAILURE.value, error_message=str(e))
        _reset_dataset_on_failure(dataset_id)
        _safe_remove(output_path, dataset_id)
        raise

    finally:
        destroy_key_sync(encryption_token)  # always destroy the key
        _safe_remove(file_path, dataset_id)  # always remove the .enc

    # Only reachable once the anonymization succeeded and its state is committed:
    # both except branches re-raise.
    generate_certificate_for_dataset(dataset_id)

    return result


# Helpers


def _read_csv_strict(
    reader, dataset_id: int, n_rows: int | None = None
) -> pl.DataFrame:
    """
    Reads a CSV with Polars, converting its vague parser errors into a clear,
    domain-level MalformedDatasetException.
    """
    try:
        return pl.read_csv(reader, infer_schema=False, n_rows=n_rows)
    except pl.exceptions.ComputeError as e:
        logger.error(f"Dataset {dataset_id}: Malformed CSV rejected: {str(e)}")
        raise MalformedDatasetException(
            "The file is not a valid, consistent CSV: some rows have a different "
            "number of columns than the header. Please re-export the file with a "
            "fixed schema (same columns and order on every row)."
        ) from e


def _check_memory_budget(file_size_mb: float, method: str, dataset_id: int) -> None:
    """
    Reject non-streamable dataset-level strategies (k-anonymity) when the file
    is too large to safely load into memory.  CSV expands ~5x in a DataFrame,
    so we guard before the eager path loads it.
    """
    estimated_df_mb = file_size_mb * 5
    if estimated_df_mb > settings.POLARS_MAX_MEMORY_MB:
        raise DatasetValidationException(
            f"Dataset {dataset_id} ({file_size_mb:.1f} MB) is too large for the "
            f"'{method}' method, which loads the full dataset into memory "
            f"(~{estimated_df_mb:.0f} MB estimated). "
            f"Use a streaming-compatible method (e.g. differential_privacy) "
            f"or reduce the file size below ~{settings.POLARS_MAX_MEMORY_MB // 5} MB."
        )


def _apply_masking_streaming(
    file_path: str,
    key: bytes,
    columns: list[str],
    config: MaskingConfig,
    dataset_id: int,
    reporter: "callable | None" = None,
) -> str:
    """
    Masks a column-level strategy in a memory-bounded streaming pass.

    Streams the decrypted CSV in batches (via _iter_decrypted_batches), masks
    each batch column by column, and appends it to the output. Only one batch is
    ever held in memory, so a multi-GB upload doesn't require multi-GB of RAM.

    Empty strings are left untouched (normalize_nulls=False) so a column-level
    strategy's ``apply`` sees the raw field, preserving the pre-streaming
    behaviour of this path.

    Plaintext is never written to disk: decryption stays in memory and only the
    already-anonymized output is persisted.
    """
    strategy_cls = MaskingRegistry.get(config.method)
    strategy: MaskingStrategy = strategy_cls(**config.params)

    batches = _iter_decrypted_batches(file_path, key, columns, normalize_nulls=False)
    return _stream_masked_batches_to_csv(
        batches,
        lambda batch_df: batch_df.with_columns(
            [strategy.apply_expr(pl.col(col)).alias(col) for col in columns]
        ),
        reporter=reporter,
    )


def _stream_masked_batches_to_csv(
    batches, transform, reporter: "callable | None" = None
) -> str:
    """
    Consumes a (header, batch_df) generator, applies ``transform`` to each
    data batch, and streams the result to a fresh anonymized CSV.

    Shared writer for every streaming path (column-level and the differential
    privacy two-pass). Handles the header-only file (writes an empty CSV carrying
    just the schema) and the fully empty file (raises), and never holds more than
    one batch in memory. The output file is only created once the first batch is
    in hand (so an empty input raises before any file exists), and a failure
    after writing has started removes the partial file, so a malformed input
    never leaves an orphan behind.
    """
    iterator = iter(batches)
    try:
        first = next(iterator)
    except StopIteration:
        raise MalformedDatasetException("The file is empty.")

    header = first[0]
    output_path = _build_output_path("anonymized")
    batch_count = 0
    try:
        with open(output_path, "wb") as out:
            wrote_header = False
            for _, batch_df in itertools.chain([first], iterator):
                if batch_df is None:
                    continue
                transform(batch_df).write_csv(out, include_header=not wrote_header)
                wrote_header = True
                batch_count += 1
                if reporter:
                    reporter(batch_count)

            if not wrote_header:
                schema = {name: pl.Utf8 for name in header}
                pl.DataFrame(schema=schema).write_csv(out, include_header=True)
    except Exception:
        try:
            os.remove(output_path)
        except OSError:
            pass
        raise

    if not os.path.exists(output_path):
        raise FileNotFoundException(f"Failed to create output file at {output_path}")

    return output_path


def _iter_decrypted_batches(
    file_path: str,
    key: bytes,
    columns: list[str],
    *,
    normalize_nulls: bool = True,
):
    """
    Streams the decrypted CSV, yielding (header, batch_df) pairs of at most
    settings.STREAM_BATCH_SIZE rows.

    batch_df is an all-Utf8 DataFrame. When normalize_nulls is true (the
    default, used by the dataset-level two-pass path), the target columns' empty
    strings are mapped to null so a batch is parsed exactly like the eager
    pl.read_csv path. Column-level masking passes normalize_nulls=False to
    keep empty fields as "", matching that path's long-standing behaviour. A
    header-only file yields a single (header, None) pair so callers still
    learn the schema.

    Plaintext never touches disk: decryption stays in memory and the caller
    persists only the already-masked output. The .enc file is re-opened and
    re-decrypted on every call, so a two-pass strategy decrypts it twice.
    """
    norm_cols = columns if normalize_nulls else []
    with open(file_path, "rb") as f:
        reader = io.BufferedReader(DecryptedReader(decrypt_stream(f, key)))
        text = io.TextIOWrapper(reader, encoding="utf-8", newline="")
        csv_reader = csv.reader(text)

        try:
            header = next(csv_reader)
        except StopIteration:
            return  # fully empty file (no header)

        _validate_columns(header, columns)
        schema = {name: pl.Utf8 for name in header}

        batch: list[list[str]] = []
        yielded = False
        for line_no, row in enumerate(csv_reader, start=2):
            if len(row) != len(header):
                raise MalformedDatasetException(
                    f"Row {line_no} has {len(row)} columns, expected {len(header)}. "
                    "The file is not a valid, consistent CSV."
                )
            batch.append(row)
            if len(batch) >= settings.STREAM_BATCH_SIZE:
                yield header, _build_batch_df(batch, schema, norm_cols)
                yielded = True
                batch = []

        if batch:
            yield header, _build_batch_df(batch, schema, norm_cols)
            yielded = True

        if not yielded:
            yield header, None  # header only, no data rows


def _build_batch_df(
    batch: list[list[str]], schema: dict, columns: list[str]
) -> pl.DataFrame:
    """Builds a batch DataFrame, mapping the target columns' empty strings to null."""
    df = pl.DataFrame(batch, schema=schema, orient="row")
    if columns:
        df = df.with_columns(
            [
                pl.when(pl.col(c) == "")
                .then(pl.lit(None, dtype=pl.Utf8))
                .otherwise(pl.col(c))
                .alias(c)
                for c in columns
            ]
        )
    return df


def _apply_dataset_streaming(
    file_path: str,
    key: bytes,
    columns: list[str],
    config: MaskingConfig,
    dataset_id: int,
    reporter: "callable | None" = None,
) -> str:
    """
    Two-pass streaming for a StreamableDatasetMaskingStrategy (differential
    privacy). Pass 1 streams the file to gather global per-column statistics;
    pass 2 streams it again, perturbing each batch with those stats and appending
    it to the output. Only one batch is ever held in memory, so a multi-GB upload
    doesn't require multi-GB of RAM.
    """
    strategy_cls = MaskingRegistry.get(config.method)
    strategy: StreamableDatasetMaskingStrategy = strategy_cls(**config.params)

    # gather global stats.
    accumulator = strategy.new_stats_accumulator(columns)
    header = None
    for hdr, batch_df in _iter_decrypted_batches(file_path, key, columns):
        header = hdr
        if batch_df is not None:
            strategy.update_stats(accumulator, batch_df, columns)

    if header is None:
        raise MalformedDatasetException("The file is empty.")

    stats = strategy.finalize_stats(accumulator)

    # perturb batch by batch and stream to the output file.
    return _stream_masked_batches_to_csv(
        _iter_decrypted_batches(file_path, key, columns),
        lambda batch_df: strategy.apply_with_stats(batch_df, columns, stats),
        reporter=reporter,
    )


def _apply_masking_columnwise(
    df: pl.DataFrame, columns: list[str], config: MaskingConfig
) -> str:
    """Applies a column-level masking strategy to an in-memory DataFrame."""
    _validate_columns(df.columns, columns)

    strategy_cls = MaskingRegistry.get(config.method)
    strategy: MaskingStrategy = strategy_cls(**config.params)

    lf = df.lazy().with_columns(
        [strategy.apply_expr(pl.col(col)).alias(col) for col in columns]
    )

    output_path = _build_output_path("anonymized")
    lf.collect().write_csv(output_path)

    if not os.path.exists(output_path):
        raise FileNotFoundException(f"Failed to create output file at {output_path}")

    return output_path


def _apply_masking_eager(
    df: pl.DataFrame, columns: list[str], strategy: DatasetMaskingStrategy
) -> str:
    """Applies a dataset-level DatasetMaskingStrategy to a full in-memory DataFrame."""
    _validate_columns(df.columns, columns)

    df = strategy.apply_dataframe(df, columns)

    output_path = _build_output_path("anonymized")
    df.write_csv(output_path)
    return output_path


def _build_output_path(label: str) -> str:
    processed_dir = settings.PROCESSED_DIR
    processed_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{label}_anonymized_{uuid.uuid4().hex[:8]}.csv"
    return str(processed_dir / filename)


def _validate_columns(available: list[str], requested: list[str]) -> None:
    missing = [c for c in requested if c not in available]
    if missing:
        raise ColumnsNotFoundException(missing)


def _update_dataset_file_path_and_algorithm(
    dataset_id: int, new_file_path: str, algorithm: str | None = None
) -> None:
    with SyncSessionLocal() as db:
        dataset = db.get(Dataset, dataset_id)
        if dataset:
            old_file_path = dataset.file_path

            if old_file_path and old_file_path != new_file_path:
                try:
                    if os.path.exists(old_file_path):
                        os.remove(old_file_path)
                        logger.info(
                            f"Dataset {dataset_id}: Old file removed: {old_file_path}"
                        )
                except OSError as e:
                    logger.warning(
                        f"Dataset {dataset_id}: Could not remove old file {old_file_path}: {e}"
                    )

            dataset.file_path = new_file_path
            dataset.anonymization_algorithm = algorithm
            dataset.status = DatasetStatus.PROCESSED
            db.commit()
        else:
            logger.warning(f"Dataset {dataset_id} not found for path update.")


def _reset_dataset_on_failure(dataset_id: int) -> None:
    """Reset dataset status to METADATA_ONLY so the detail page doesn't show a stuck progress bar."""
    from app.models.dataset import Dataset

    try:
        with SyncSessionLocal() as db:
            dataset = db.execute(
                select(Dataset).where(Dataset.id == dataset_id)
            ).scalar_one_or_none()
            if dataset:
                dataset.status = "METADATA_ONLY"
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
) -> None:
    """
    Records the task's outcome on its BackgroundTask row so the status endpoint
    can report it. This makes the database the source of truth: when the first
    task in the chain fails, the second never runs and Celery reports its id as
    PENDING forever, so polling Celery alone would never surface the failure.
    """
    if not task_id:
        return
    try:
        logger.info(
            f"Updating task {task_id} status={status} progress={progress} stage={stage}"
        )
        with SyncSessionLocal() as db:
            task = db.execute(
                select(BackgroundTask).where(BackgroundTask.task_id == task_id)
            ).scalar_one_or_none()
            if task is None:
                logger.warning(f"BackgroundTask {task_id} not found for status update")
                return

            task.status = status
            if error_message is not None:
                task.error_message = error_message
            # Merge progress info into meta_data
            meta = dict(task.meta_data or {})
            if result is not None:
                meta["result"] = result
            if progress is not None:
                meta["progress"] = progress
            if stage is not None:
                meta["stage"] = stage
            task.meta_data = meta
            db.commit()
    except Exception as e:
        logger.warning(
            f"Failed to update BackgroundTask {task_id} status to {status}: {e}"
        )


def _safe_remove(path: str | None, dataset_id: int) -> None:
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
            logger.info(f"Dataset {dataset_id}: File removed {path}")
    except OSError as e:
        logger.warning(f"Dataset {dataset_id}: Failed to remove file {path}: {e}")
