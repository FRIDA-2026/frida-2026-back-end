import io
import polars as pl
import os
import logging
import uuid
from pathlib import Path

from app.core.celery_app import celery_app
from app.core.exceptions import FileNotFoundException, ColumnsNotFoundException
from app.schemas.anonymization import MaskingConfig
from app.services.strategies.base import MaskingRegistry, MaskingStrategy, DatasetMaskingStrategy
from app.services.strategies import proportional, structure_aware, k_anonymity
from app.core.database import SyncSessionLocal
from app.core.config import settings
from app.core.encryption import get_key_sync, destroy_key_sync, decrypt_stream
from app.models.dataset import Dataset, DatasetStatus
from app.models.user import User

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="app.tasks.dataset.process_csv")
def process_dataset_task(self, dataset_id: int, file_path: str, encryption_token: str):
    """
    Validates and processes an encrypted CSV dataset.
    Decrypts in memory only — plaintext never touches disk.
    """
    logger.info(f"Started processing dataset {dataset_id} from {file_path}")

    try:
        if not os.path.exists(file_path):
            raise FileNotFoundException(f"File not found at {file_path}")

        file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
        logger.info(f"Dataset {dataset_id}: File size {file_size_mb:.2f}MB")

        key = get_key_sync(encryption_token)
        with open(file_path, "rb") as f:
            plaintext = decrypt_stream(f, key)

        buf = io.BytesIO(plaintext)
        del plaintext  # free memory immediately

        lazy_df = pl.read_csv(buf, infer_schema=False).lazy()

        chunk_idx = 0
        total_rows = 0

        for df_chunk in lazy_df.collect_batches():
            rows_in_this_chunk = df_chunk.height
            total_rows += rows_in_this_chunk
            chunk_idx += 1

            self.update_state(
                state="PROGRESS",
                meta={
                    "stage": "processing",
                    "dataset_id": dataset_id,
                    "chunk": chunk_idx,
                    "rows_in_chunk": rows_in_this_chunk,
                    "total_rows_processed": total_rows,
                }
            )
            logger.debug(
                f"Dataset {dataset_id}: Chunk {chunk_idx} - "
                f"{rows_in_this_chunk} rows (total: {total_rows})"
            )

        logger.info(
            f"Dataset {dataset_id}: Processing completed - "
            f"{chunk_idx} chunks, {total_rows} total rows"
        )

        return {
            "status": "processed",
            "dataset_id": dataset_id,
            "file_path": file_path,
            "encryption_token": encryption_token, # pass the token on to the next task
            "total_chunks": chunk_idx,
            "total_rows": total_rows,
            "file_size_mb": file_size_mb,
        }

    except FileNotFoundException as e:
        logger.error(f"Dataset {dataset_id}: {str(e)}")
        self.update_state(state="FAILURE", meta={"error": str(e), "error_type": "FileNotFound"})
        destroy_key_sync(encryption_token)
        _safe_remove(file_path, dataset_id)
        raise

    except Exception as e:
        logger.error(f"Dataset {dataset_id}: Unexpected error during processing: {str(e)}", exc_info=True)
        self.update_state(state="FAILURE", meta={"error": str(e), "error_type": type(e).__name__})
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

        key = get_key_sync(encryption_token)
        with open(file_path, "rb") as f:
            plaintext = decrypt_stream(f, key)

        buf = io.BytesIO(plaintext)
        del plaintext  # free memory immediately

        config = MaskingConfig(method=method, params=params)
        strategy_cls = MaskingRegistry.get(config.method)

        if issubclass(strategy_cls, DatasetMaskingStrategy):
            strategy = strategy_cls(**config.params)
            output_path = _apply_masking_eager_from_buffer(buf, columns, strategy)
        else:
            output_path = _apply_masking_streaming_from_buffer(buf, columns, config)

        logger.info(f"Dataset {dataset_id}: Anonymized file written to {output_path}")

        _update_dataset_file_path_and_algorithm(dataset_id, output_path, algorithm=method)

        logger.info(f"Dataset {dataset_id}: file_path updated in database")

        return {
            "status": "completed",
            "dataset_id": dataset_id,
            "output_path": output_path,
            "method": method,
            "columns": columns,
        }

    except ColumnsNotFoundException as e:
        logger.error(f"Dataset {dataset_id}: Columns not found {str(e)}")
        self.update_state(state="FAILURE", meta={"error": str(e), "error_type": "ColumnsNotFound"})
        _safe_remove(output_path, dataset_id)
        raise

    except Exception as e:
        logger.error(f"Dataset {dataset_id}: Unexpected error during anonymization: {str(e)}", exc_info=True)
        self.update_state(state="FAILURE", meta={"error": str(e), "error_type": type(e).__name__})
        _safe_remove(output_path, dataset_id)
        raise

    finally:
        destroy_key_sync(encryption_token)  # always destroy the key
        _safe_remove(file_path, dataset_id)  # always remove the .enc


# Helpers

def _apply_masking_streaming_from_buffer(buf: io.BytesIO, columns: list[str], config: MaskingConfig) -> str:
    """Applies column-level masking strategy from an in-memory buffer."""
    df = pl.read_csv(buf, infer_schema=False)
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


def _apply_masking_eager_from_buffer(buf: io.BytesIO, columns: list[str], strategy: DatasetMaskingStrategy) -> str:
    """Loads full CSV from buffer, applies DatasetMaskingStrategy, writes output."""
    df = pl.read_csv(buf, infer_schema=False)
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


def _update_dataset_file_path_and_algorithm(dataset_id: int, new_file_path: str, algorithm: str = None) -> None:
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


def _safe_remove(path: str | None, dataset_id: int) -> None:
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
            logger.info(f"Dataset {dataset_id}: File removed {path}")
    except OSError as e:
        logger.warning(f"Dataset {dataset_id}: Failed to remove file {path}: {e}")