import anyio
import logging
import os
import uuid
from celery import chain
from pydantic import ValidationError as PydanticValidationError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.models.background_task import BackgroundTask, TaskStatus, TaskType
from app.models.dataset import DatasetStatus
from app.services.strategies.base import MaskingRegistry
from app.services.strategies import (
    proportional,
    structure_aware,
    k_anonymity,
    differential_privacy,
)
from app.schemas.anonymization import MaskingConfig
from app.core.exceptions import (
    ValidationException,
    InternalServerException,
    DatasetFileTypeException,
)
from app.core.config import settings
from app.core.encryption import (
    generate_and_store_key,
    destroy_key,
    encrypt_chunk,
    CHUNK_SIZE,
)

logger = logging.getLogger(__name__)


class AnonymizationService:
    def __init__(self, dataset_repository, dataset_service):
        self.dataset_repository = dataset_repository
        self.dataset_service = dataset_service

    @staticmethod
    def get_algorithms() -> list[dict]:
        return MaskingRegistry.list_all()

    @staticmethod
    def _validate_csv_file(file) -> None:
        """Type-only gate: only .csv datasets are accepted."""
        filename = getattr(file, "filename", None) or ""
        if not filename.lower().endswith(".csv"):
            raise DatasetFileTypeException("Only CSV files are allowed.")

    def validate_config(self, columns: list[str], algorithm: str, params: dict) -> None:
        if not columns:
            raise ValidationException(message="At least one column must be selected.")

        strategy_cls = MaskingRegistry.get(algorithm)
        try:
            strategy_cls.params_schema(**params)
        except PydanticValidationError as e:
            raise ValidationException(
                message="Invalid params for algorithm.",
                details=[
                    {
                        "field": ".".join(str(part) for part in error["loc"])
                        if error["loc"]
                        else "unknown",
                        "message": error["msg"],
                    }
                    for error in e.errors()
                ],
            ) from e

    async def submit_anonymization(
        self,
        dataset_id: int,
        file,
        columns: list[str],
        method: str,
        params: dict,
        user,
    ) -> dict:
        """
        1 Validates dataset ownership.
        2 Validates algorithm config.
        3 Saves the uploaded file to a temp path.
        4 Dispatches the process -> anonymize Celery chain.
        5 Returns a dict with task_id, status and a message.
        """
        await self.dataset_service.get_dataset(dataset_id, user)
        self._validate_csv_file(file)
        self.validate_config(columns, method, params)

        encryption_token = str(uuid.uuid4())
        key = await generate_and_store_key(encryption_token)

        temp_path, file_size_mb = await self._save_temp_file(file, key)

        # The task_id is our own correlation id (not Celery's). The workers locate
        # this BackgroundTask row by it to record PROCESSING/SUCCESS/FAILURE, so it
        # must be threaded into the chain. The row is created BEFORE dispatch so a
        # fast worker can never run before the row it needs to update exists.
        task_id = str(uuid.uuid4())
        try:
            await self.dataset_service.task_repository.create(
                BackgroundTask(
                    task_id=task_id,
                    task_type=TaskType.ANONYMIZATION.value,
                    status=TaskStatus.PENDING.value,
                    meta_data={
                        "dataset_id": dataset_id,
                        "user_id": user.id,
                        "method": method,
                        "columns": columns,
                        "file_size_mb": round(file_size_mb, 2),
                        "progress": 0,
                        "stage": "queued",
                    },
                )
            )
            await self.dataset_service.repository.db.commit()
        except Exception as e:
            await self._remove_file(temp_path)
            await destroy_key(encryption_token)
            logger.error(
                f"Dataset {dataset_id}: Failed to persist BackgroundTask: {e}",
                exc_info=True,
            )
            raise InternalServerException(
                "Could not enqueue anonymization. Please try again."
            ) from e

        try:
            self._dispatch_chain(
                dataset_id=dataset_id,
                temp_path=temp_path,
                columns=columns,
                method=method,
                params=params,
                file_size_mb=file_size_mb,
                encryption_token=encryption_token,
                task_id=task_id,
            )

            # Only set dataset to PROCESSING after chain is successfully dispatched.
            # If dispatch fails, the dataset stays at its previous status.
            dataset = await self.dataset_service.get_dataset_for_update(
                dataset_id, user
            )
            dataset.status = DatasetStatus.PROCESSING
            await self.dataset_service.repository.db.commit()
        except Exception as e:
            await self._remove_file(temp_path)
            await destroy_key(encryption_token)
            await self._mark_task_failed(task_id, "Could not enqueue anonymization.")
            logger.error(f"Dataset {dataset_id}: Failed to dispatch chain {e}")
            raise InternalServerException(
                "Could not enqueue anonymization. Please try again."
            ) from e

        return {
            "status": TaskStatus.PROCESSING.value,
            "task_id": task_id,
            "message": f"File uploaded ({file_size_mb:.2f}MB). Anonymization queued.",
        }

    async def _mark_task_failed(self, task_id: str, message: str) -> None:
        """Marks an already-persisted BackgroundTask as failed."""
        try:
            task = await self.dataset_service.task_repository.get_by_task_id(task_id)
            if task:
                task.status = TaskStatus.FAILURE.value
                task.error_message = message
                await self.dataset_service.repository.db.commit()
        except Exception as e:
            logger.error(f"Failed to mark task {task_id} as failed: {e}", exc_info=True)

    async def _save_temp_file(self, file, key: bytes) -> tuple[str, float]:
        """
        Streams file from upload, encrypts chunk by chunk, saves .enc to disk.
        Returns the temp file path and size in MB.
        """
        temp_path = settings.TEMP_DIR / f"{uuid.uuid4()}_{file.filename}.enc"
        temp_path.parent.mkdir(parents=True, exist_ok=True)

        aesgcm = AESGCM(key)
        file_size_bytes = 0

        try:
            async with await anyio.open_file(str(temp_path), "wb") as enc_file:
                seq = 0
                while True:
                    chunk = await file.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    file_size_bytes += len(chunk)
                    if file_size_bytes > settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024:
                        raise DatasetFileTypeException(
                            f"File exceeds maximum size of {settings.MAX_UPLOAD_SIZE_MB}MB."
                        )
                    await enc_file.write(
                        encrypt_chunk(aesgcm, chunk, seq, is_last=False)
                    )
                    seq += 1
                # Empty sentinel marks a complete stream so truncation is detectable.
                await enc_file.write(encrypt_chunk(aesgcm, b"", seq, is_last=True))
        except DatasetFileTypeException:
            await self._remove_file(str(temp_path))
            raise
        except Exception as e:
            await self._remove_file(str(temp_path))
            logger.error(f"Failed to save encrypted temp file: {e}")
            raise InternalServerException("Could not save the uploaded file.") from e

        return str(temp_path), file_size_bytes / (1024 * 1024)

    async def _remove_file(self, path: str) -> None:
        """Removes a file in a thread to avoid blocking the event loop."""
        if not path:
            return

        def sync_remove():
            if os.path.exists(path):
                os.remove(path)

        await anyio.to_thread.run_sync(sync_remove)

    @staticmethod
    def _get_queue_config(file_size_mb: float) -> tuple[str, str]:
        is_large = file_size_mb >= settings.LARGE_DATASET_THRESHOLD_MB
        queue = "large_datasets" if is_large else "small_datasets"
        routing_key = "dataset.large" if is_large else "dataset.small"
        return queue, routing_key

    def _dispatch_chain(
        self,
        dataset_id: int,
        temp_path: str,
        columns: list[str],
        method: str,
        params: dict,
        file_size_mb: float,
        encryption_token: str,
        task_id: str,
    ) -> None:
        """Builds and dispatches the process -> anonymize chain, threading task_id to both steps."""
        from app.tasks.dataset import process_dataset_task, anonymize_and_persist_task

        queue_name, routing_key = self._get_queue_config(file_size_mb)

        anonymization_chain = chain(
            process_dataset_task.s(
                dataset_id, temp_path, encryption_token, task_id
            ).set(
                queue=queue_name,
                routing_key=routing_key,
            ),
            anonymize_and_persist_task.s(
                dataset_id=dataset_id,
                columns=columns,
                method=method,
                params=params,
                encryption_token=encryption_token,
                task_id=task_id,
            ).set(
                queue=queue_name,
                routing_key=routing_key,
            ),
        )

        result = anonymization_chain.apply_async()
        logger.info(
            f"Dataset {dataset_id}: chain dispatched "
            f"[method={method}, queue={queue_name}, task_id={task_id}, celery_id={result.id}]"
        )
