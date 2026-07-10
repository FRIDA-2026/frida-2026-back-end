import io
import csv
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
from app.services.strategies.base import MaskingRegistry, MaskingStrategy, DatasetMaskingStrategy
from app.services.strategies import proportional, structure_aware, k_anonymity
from app.core.database import SyncSessionLocal
from app.core.config import settings
from app.core.encryption import get_key_sync, destroy_key_sync, decrypt_stream, DecryptedReader
from app.models.dataset import Dataset, DatasetStatus
from app.models.background_task import BackgroundTask, TaskStatus
from sqlalchemy import select

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="app.tasks.dataset.process_csv")
def process_dataset_task(self, dataset_id: int, file_path: str, encryption_token: str, task_id: str | None = None):
    """
    Validates an encrypted CSV dataset without fully decrypting it.
    Decrypts in memory only — plaintext never touches disk.

    Only the header is decrypted/parsed here (the key works and the file is a
    valid CSV). The full decryption happens once, in anonymize_and_persist_task,
    to avoid paying the decrypt cost twice.
    """
    logger.info(f"Started processing dataset {dataset_id} from {file_path}")

    try:
        _update_task_status(task_id, TaskStatus.PROCESSING.value)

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

        return {
            "status": "validated",
            "dataset_id": dataset_id,
            "file_path": file_path,
            "encryption_token": encryption_token, # pass the token on to the next task
            "columns": columns,
            "file_size_mb": file_size_mb,
        }

    except FileNotFoundException as e:
        logger.error(f"Dataset {dataset_id}: {str(e)}")
        _update_task_status(task_id, TaskStatus.FAILURE.value, error_message=str(e))
        destroy_key_sync(encryption_token)
        _safe_remove(file_path, dataset_id)
        raise

    except Exception as e:
        logger.error(f"Dataset {dataset_id}: Unexpected error during processing: {str(e)}", exc_info=True)
        _update_task_status(task_id, TaskStatus.FAILURE.value, error_message=str(e))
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
    logger.info(f"Started anonymization of dataset {dataset_id} using method '{method}' on columns {columns}")

    output_path = None

    try:
        self.update_state(
            state="PROGRESS",
            meta={
                "stage": "anonymizing",
                "dataset_id": dataset_id,
                "method": method,
                "columns": columns,
            }
        )

        config = MaskingConfig(method=method, params=params)
        strategy_cls = MaskingRegistry.get(config.method)

        # Dataset-level strategies (e.g. k-anonymity) need the whole dataset in
        # memory, they can't be streamed. Column-level strategies are row-
        # independent, so large files are masked batch-by-batch to bound memory.
        is_dataset_level = issubclass(strategy_cls, DatasetMaskingStrategy)
        file_size_mb = process_result.get("file_size_mb", 0)

        # Pre-flight memory guard: dataset-level strategies (k-anonymity) load
        # the full DataFrame. CSV strings inflate ~10x in Polars memory, so
        # reject files whose estimated memory exceeds the Polars budget.
        if is_dataset_level:
            _check_memory_budget(file_size_mb, method, dataset_id)

        use_streaming = (
            not is_dataset_level
            and file_size_mb >= settings.LARGE_DATASET_THRESHOLD_MB
        )

        key = get_key_sync(encryption_token)

        if use_streaming:
            logger.info(f"Dataset {dataset_id}: Using streaming masking ({file_size_mb:.2f}MB)")
            output_path = _apply_masking_streaming(file_path, key, columns, config, dataset_id)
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

        _update_dataset_file_path_and_algorithm(dataset_id, output_path, algorithm=method)

        logger.info(f"Dataset {dataset_id}: file_path updated in database")

        result = {
            "status": "completed",
            "dataset_id": dataset_id,
            "output_path": output_path,
            "method": method,
            "columns": columns,
        }
        _update_task_status(task_id, TaskStatus.SUCCESS.value, result=result)
        return result

    except ColumnsNotFoundException as e:
        logger.error(f"Dataset {dataset_id}: Columns not found {str(e)}")
        _update_task_status(task_id, TaskStatus.FAILURE.value, error_message=str(e))
        _safe_remove(output_path, dataset_id)
        raise

    except Exception as e:
        logger.error(f"Dataset {dataset_id}: Unexpected error during anonymization: {str(e)}", exc_info=True)
        _update_task_status(task_id, TaskStatus.FAILURE.value, error_message=str(e))
        _safe_remove(output_path, dataset_id)
        raise

    finally:
        destroy_key_sync(encryption_token)  # always destroy the key
        _safe_remove(file_path, dataset_id)  # always remove the .enc


# Helpers

def _read_csv_strict(reader, dataset_id: int, n_rows: int | None = None) -> pl.DataFrame:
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


def _apply_masking_streaming(
    file_path: str,
    key: bytes,
    columns: list[str],
    config: MaskingConfig,
    dataset_id: int,
) -> str:
    """
    Masks a column-level strategy in a memory-bounded streaming pass.

    Reads the decrypted CSV record by record (quote-safe, via the csv module),
    masks it in batches of ``settings.STREAM_BATCH_SIZE`` rows, and appends each
    masked batch to the output file. Only one batch is ever held in memory, so a
    multi-GB upload doesn't require multi-GB of RAM.

    Plaintext is never written to disk: decryption stays in memory and only the
    already-anonymized output is persisted.
    """
    strategy_cls = MaskingRegistry.get(config.method)
    strategy: MaskingStrategy = strategy_cls(**config.params)
    output_path = _build_output_path("anonymized")

    with open(file_path, "rb") as f:
        reader = io.BufferedReader(DecryptedReader(decrypt_stream(f, key)))
        text = io.TextIOWrapper(reader, encoding="utf-8", newline="")
        csv_reader = csv.reader(text)

        try:
            header = next(csv_reader)
        except StopIteration:
            raise MalformedDatasetException("The file is empty.")

        _validate_columns(header, columns)
        schema = {name: pl.Utf8 for name in header}

        with open(output_path, "wb") as out:
            wrote_header = False
            batch: list[list[str]] = []

            for line_no, row in enumerate(csv_reader, start=2):
                if len(row) != len(header):
                    raise MalformedDatasetException(
                        f"Row {line_no} has {len(row)} columns, expected {len(header)}. "
                        "The file is not a valid, consistent CSV."
                    )
                batch.append(row)
                if len(batch) >= settings.STREAM_BATCH_SIZE:
                    _flush_masked_batch(batch, schema, columns, strategy, out, not wrote_header)
                    wrote_header = True
                    batch.clear()

            if batch:
                _flush_masked_batch(batch, schema, columns, strategy, out, not wrote_header)
                wrote_header = True

            if not wrote_header:
                pl.DataFrame(schema=schema).write_csv(out, include_header=True)

    if not os.path.exists(output_path):
        raise FileNotFoundException(f"Failed to create output file at {output_path}")

    return output_path


def _flush_masked_batch(
    batch: list[list[str]],
    schema: dict,
    columns: list[str],
    strategy: MaskingStrategy,
    out,
    include_header: bool,
) -> None:
    """Masks one batch of rows and appends it to the open output file handle."""
    df = pl.DataFrame(batch, schema=schema, orient="row")
    df = df.with_columns([
        strategy.apply_expr(pl.col(col)).alias(col)
        for col in columns
    ])
    df.write_csv(out, include_header=include_header)


def _apply_masking_columnwise(df: pl.DataFrame, columns: list[str], config: MaskingConfig) -> str:
    """Applies a column-level masking strategy to an in-memory DataFrame."""
    _validate_columns(df.columns, columns)

    strategy_cls = MaskingRegistry.get(config.method)
    strategy: MaskingStrategy = strategy_cls(**config.params)

    lf = df.lazy().with_columns([
        strategy.apply_expr(pl.col(col)).alias(col)
        for col in columns
    ])

    output_path = _build_output_path("anonymized")
    lf.collect().write_csv(output_path)

    if not os.path.exists(output_path):
        raise FileNotFoundException(f"Failed to create output file at {output_path}")

    return output_path


def _apply_masking_eager(df: pl.DataFrame, columns: list[str], strategy: DatasetMaskingStrategy) -> str:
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


def _update_dataset_file_path_and_algorithm(dataset_id: int, new_file_path: str, algorithm: str | None = None) -> None:
    with SyncSessionLocal() as db:
        dataset = db.get(Dataset, dataset_id)
        if dataset:
            old_file_path = dataset.file_path

            if old_file_path and old_file_path != new_file_path:
                try:
                    if os.path.exists(old_file_path):
                        os.remove(old_file_path)
                        logger.info(f"Dataset {dataset_id}: Old file removed: {old_file_path}")
                except OSError as e:
                    logger.warning(f"Dataset {dataset_id}: Could not remove old file {old_file_path}: {e}")

            dataset.file_path = new_file_path
            dataset.anonymization_algorithm = algorithm
            dataset.status = DatasetStatus.PROCESSED.value
            db.commit()
        else:
            logger.warning(f"Dataset {dataset_id} not found for path update.")


def _update_task_status(
    task_id: str | None,
    status: str,
    error_message: str | None = None,
    result: dict | None = None,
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
            if result is not None:
                # JSON column: reassign a new dict so SQLAlchemy detects the change.
                meta = dict(task.meta_data or {})
                meta["result"] = result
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


def _check_memory_budget(
    file_size_mb: float,
    method: str,
    dataset_id: int,
) -> None:
    """
    Reject dataset-level anonymization jobs whose estimated in-memory size
    exceeds the Polars memory budget.

    CSV strings inflate ~12x in a Polars DataFrame (columnar metadata +
    string heap). This is a heuristic, not exact — it errs on the safe side
    to prevent OOM crashes on the worker.
    """
    CSV_TO_POLARS_INFLATION = 12
    estimated_mb = file_size_mb * CSV_TO_POLARS_INFLATION
    budget_mb = settings.POLARS_MAX_MEMORY_MB

    if estimated_mb > budget_mb:
        raise DatasetValidationException(
            f"Dataset too large for {method}. "
            f"Estimated in-memory size: ~{estimated_mb:.0f} MB "
            f"(Polars budget: {budget_mb} MB). "
            f"Try a column-level algorithm (proportional / structure-aware) instead."
        )

    logger.info(
        f"Dataset {dataset_id}: Memory budget OK — "
        f"estimated ~{estimated_mb:.0f} MB / {budget_mb} MB"
    )