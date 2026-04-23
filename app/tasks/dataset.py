import polars as pl
import os
import logging

from app.core.celery_app import celery_app
from app.core.exceptions import FileNotFoundException

logger = logging.getLogger(__name__)

@celery_app.task(bind=True, name="app.tasks.dataset.process_csv")
def process_dataset_task(self, dataset_id: int, file_path: str):
    """
    Processes a CSV dataset using Polars with chunking (100.000 rows)
    """
    # batch_size = 100_000

    try:
        if not os.path.exists(file_path):
            raise FileNotFoundException("File not found.")
        
        lazy_df = pl.scan_csv(file_path)

        chunk_idx = 0
        for df_chunk in lazy_df.collect_batches():
            rows_in_this_chunk = df_chunk.height

            chunk_idx += 1
            self.update_state(
                state="PROGRESS",
                meta={
                    "chunk": chunk_idx,
                    "last_chunk_rows": rows_in_this_chunk
                }
            )
            logger.info(f"Dataset {dataset_id}: processed chunk {chunk_idx}")

        return {
            "status": "completed",
            "dataset_id": dataset_id,
            "total_batches": chunk_idx
        }

    except Exception as e:
        logger.error(f"Error processing dataset {dataset_id}: {str(e)}")
        self.update_state(state="FAILURE", meta={"error": str(e)})
        raise e

    finally:
        if os.path.exists(file_path):
            os.remove(file_path)
            logger.info(f"Temporary file removed: {file_path}")
