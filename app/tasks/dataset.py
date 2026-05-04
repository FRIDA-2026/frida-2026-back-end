import polars as pl
import os
import logging

from app.core.celery_app import celery_app
from app.core.exceptions import FileNotFoundException

logger = logging.getLogger(__name__)

@celery_app.task(bind=True, name="app.tasks.dataset.process_csv")
def process_dataset_task(self, dataset_id: int, file_path: str):
    """
    Processes a CSV dataset using Polars with chunking.
    Updates progress and cleans up temporary files.
    """
    logger.info(f"Started processing dataset {dataset_id} from {file_path}")

    try:
        if not os.path.exists(file_path):
            raise FileNotFoundException(f"File not found at {file_path}")
        
        file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
        logger.info(f"Dataset {dataset_id}: File size {file_size_mb:.2f}MB")
        
        lazy_df = pl.scan_csv(file_path)

        chunk_idx = 0
        total_rows = 0
        
        for df_chunk in lazy_df.collect_batches():
            rows_in_this_chunk = df_chunk.height
            total_rows += rows_in_this_chunk
            chunk_idx += 1

            self.update_state(
                state="PROGRESS",
                meta={
                    "dataset_id": dataset_id,
                    "chunk": chunk_idx,
                    "rows_in_chunk": rows_in_this_chunk,
                    "total_rows_processed": total_rows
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
            "status": "completed",
            "dataset_id": dataset_id,
            "total_chunks": chunk_idx,
            "total_rows": total_rows,
            "file_size_mb": file_size_mb
        }

    except FileNotFoundException as e:
        logger.error(f"Dataset {dataset_id}: {str(e)}")
        self.update_state(
            state="FAILURE",
            meta={"error": str(e), "error_type": "FileNotFound"}
        )
        raise
        
    except Exception as e:
        logger.error(
            f"Dataset {dataset_id}: Unexpected error during processing: {str(e)}",
            exc_info=True
        )
        self.update_state(
            state="FAILURE",
            meta={"error": str(e), "error_type": type(e).__name__}
        )
        raise

    finally:
        if os.path.exists(file_path):
            try:
                os.remove(file_path)
                logger.info(f"Dataset {dataset_id}: Temporary file cleaned up")
            except OSError as e:
                logger.warning(
                    f"Dataset {dataset_id}: Failed to remove temp file {file_path}: {e}"
                )
