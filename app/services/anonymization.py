import logging
import os
import uuid
from pathlib import Path

import anyio
from celery import chain
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import ValidationError as PydanticValidationError

from app.core.config import settings
from app.core.encryption import CHUNK_SIZE, destroy_key, encrypt_chunk, generate_and_store_key
from app.core.exceptions import (
    DatasetFileTypeException,
    InternalServerException,
    ValidationException,
)
from app.models.background_task import BackgroundTask, TaskStatus, TaskType
from app.models.dataset import DatasetStatus
from app.models.privacy_profile import PrivacyProfile
from app.schemas.anonymization import AnonymizeWithProfileRequest
from app.services.strategies import MaskingRegistry
from app.services.timing import JobTiming, utc_now

logger = logging.getLogger(__name__)


class AnonymizationService:
    def __init__(self, dataset_repository, dataset_service):
        self.dataset_repository = dataset_repository
        self.dataset_service = dataset_service

    @staticmethod
    def get_algorithms() -> list[dict]:
        return MaskingRegistry.list_all()

    @staticmethod
    def _validate_file_extension(file) -> None:
        """Gate: reject filenames whose extension the FormatRegistry doesn't know."""
        from app.services.formats.base import _EXTENSION_MAP

        filename = getattr(file, "filename", None) or ""
        suffix = Path(filename).suffix.lower() if filename else ""
        if suffix not in _EXTENSION_MAP:
            allowed = ", ".join(sorted(_EXTENSION_MAP.keys()))
            raise DatasetFileTypeException(f"Unsupported file type '{suffix}'. Allowed: {allowed}.")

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
                        "field": ".".join(str(part) for part in error["loc"]) if error["loc"] else "unknown",
                        "message": error["msg"],
                    }
                    for error in e.errors()
                ],
            ) from e

    async def upload_dataset(
        self,
        dataset_id: int,
        file,
        user,
    ) -> dict:
        """
        Two-phase pipeline step 1: upload a file, process it standalone.

        The file is encrypted and saved, then process_dataset_task runs
        standalone to convert it to raw canonical Parquet. The dataset
        status goes to UPLOADED. The caller can later trigger anonymization
        on the UPLOADED dataset.
        """
        task_id = str(uuid.uuid4())
        timing = JobTiming(task_id, dataset_id)
        with timing.phase("validation_parsing"):
            dataset = await self.dataset_service.get_dataset(dataset_id, user)

        if dataset.status == DatasetStatus.PROCESSED:
            raise ValidationException(
                message="Cannot upload to a dataset that has already been processed. Create a new dataset instead."
            )

        self._validate_file_extension(file)

        encryption_token, key = await self._prepare_upload_security()
        with timing.phase("upload_reception"):
            temp_path, file_size_mb = await self._save_temp_file(file, key)
        timing.data["input_size_bytes"] = round(file_size_mb * 1024 * 1024)
        timing.data["encryption_enabled"] = key is not None
        timing.data["queued_at"] = utc_now()

        try:
            await self.dataset_service.task_repository.create(
                BackgroundTask(
                    task_id=task_id,
                    task_type=TaskType.ANONYMIZATION.value,
                    status=TaskStatus.PENDING.value,
                    meta_data={
                        "dataset_id": dataset_id,
                        "operation": "upload",
                        "user_id": user.id,
                        "file_size_mb": round(file_size_mb, 2),
                        "progress": 0,
                        "stage": "queued",
                        "timing": timing.data,
                    },
                )
            )
            await self.dataset_service.repository.db.commit()
        except Exception as e:
            await self._remove_file(temp_path)
            await destroy_key(encryption_token)
            logger.error(f"Dataset {dataset_id}: Failed to persist BackgroundTask: {e}", exc_info=True)
            raise InternalServerException("Could not enqueue upload. Please try again.") from e

        try:
            self._dispatch_standalone_upload(
                dataset_id=dataset_id,
                temp_path=temp_path,
                encryption_token=encryption_token,
                file_size_mb=file_size_mb,
                task_id=task_id,
            )

            self.dataset_service.repository.db.expire(dataset)
            dataset = await self.dataset_service.get_dataset_for_update(dataset_id, user)
            if dataset.status not in (DatasetStatus.UPLOADED, DatasetStatus.PROCESSED):
                dataset.status = DatasetStatus.PROCESSING
            await self.dataset_service.repository.db.commit()
        except Exception as e:
            await self._remove_file(temp_path)
            await destroy_key(encryption_token)
            await self._mark_task_failed(task_id, "Could not enqueue upload.")
            logger.error(f"Dataset {dataset_id}: Failed to dispatch upload {e}")
            raise InternalServerException("Could not enqueue upload. Please try again.") from e

        return {
            "status": TaskStatus.PROCESSING.value,
            "task_id": task_id,
            "message": f"File uploaded ({file_size_mb:.2f}MB). Processing queued.",
        }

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
        1 Validates dataset ownership and state.
        2 If UPLOADED: dispatches anonymize_and_persist_task standalone.
        3 Otherwise: saves the file and dispatches the one-shot chain.
        """
        task_id = str(uuid.uuid4())
        timing = JobTiming(task_id, dataset_id)
        timing.data.update({"algorithm": method, "params": params})
        with timing.phase("validation_parsing"):
            dataset = await self.dataset_service.get_dataset(dataset_id, user)
            self.validate_config(columns, method, params)

        if dataset.status == DatasetStatus.UPLOADED:
            if file is not None:
                await file.close()  # file not needed for UPLOADED datasets
            return await self._submit_anonymization_on_uploaded(
                dataset_id, columns, method, params, dataset.canonical_path, user, task_id, timing
            )

        # ── One-shot path: upload + anonymize ──────────────────────
        if file is None:
            raise ValidationException(
                message="No file provided and dataset is not in UPLOADED status. "
                "Upload a file first or use POST /datasets/{id}/upload."
            )
        self._validate_file_extension(file)

        encryption_token, key = await self._prepare_upload_security()

        with timing.phase("upload_reception"):
            temp_path, file_size_mb = await self._save_temp_file(file, key)
        timing.data["input_size_bytes"] = round(file_size_mb * 1024 * 1024)
        timing.data["encryption_enabled"] = key is not None
        timing.data["queued_at"] = utc_now()

        # The task_id is our own correlation id (not Celery's). The workers locate
        # this BackgroundTask row by it to record PROCESSING/SUCCESS/FAILURE, so it
        # must be threaded into the chain. The row is created BEFORE dispatch so a
        # fast worker can never run before the row it needs to update exists.
        try:
            await self.dataset_service.task_repository.create(
                BackgroundTask(
                    task_id=task_id,
                    task_type=TaskType.ANONYMIZATION.value,
                    status=TaskStatus.PENDING.value,
                    meta_data={
                        "dataset_id": dataset_id,
                        "operation": "anonymization",
                        "user_id": user.id,
                        "method": method,
                        "columns": columns,
                        "file_size_mb": round(file_size_mb, 2),
                        "progress": 0,
                        "stage": "queued",
                        "params": params,
                        "timing": timing.data,
                    },
                )
            )
            await self.dataset_service.repository.db.commit()
        except Exception as e:
            await self._remove_file(temp_path)
            await destroy_key(encryption_token)
            logger.error(f"Dataset {dataset_id}: Failed to persist BackgroundTask: {e}", exc_info=True)
            raise InternalServerException("Could not enqueue anonymization. Please try again.") from e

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

            # Expire identity-map cache so the next load sees the actual DB
            # state. In eager/test mode the chain already committed PROCESSED
            # via SyncSessionLocal; in production the worker hasn't started yet.
            self.dataset_service.repository.db.expire(dataset)

            dataset = await self.dataset_service.get_dataset_for_update(dataset_id, user)
            if dataset.status != DatasetStatus.PROCESSED:
                dataset.status = DatasetStatus.PROCESSING
            await self.dataset_service.repository.db.commit()
        except Exception as e:
            await self._remove_file(temp_path)
            await destroy_key(encryption_token)
            await self._mark_task_failed(task_id, "Could not enqueue anonymization.")
            logger.error(f"Dataset {dataset_id}: Failed to dispatch chain {e}")
            raise InternalServerException("Could not enqueue anonymization. Please try again.") from e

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

    @staticmethod
    async def _prepare_upload_security() -> tuple[str | None, bytes | None]:
        if not settings.upload_encryption_enabled:
            return None, None
        encryption_token = str(uuid.uuid4())
        return encryption_token, await generate_and_store_key(encryption_token)

    async def _save_temp_file(self, file, key: bytes | None) -> tuple[str, float]:
        """
        Streams file from upload and writes an encrypted or plaintext temporary file.
        Returns the temp file path and size in MB.
        """
        suffix = ".enc" if key else ""
        temp_path = settings.TEMP_DIR / f"{uuid.uuid4()}_{file.filename}{suffix}"
        temp_path.parent.mkdir(parents=True, exist_ok=True)

        aesgcm = AESGCM(key) if key else None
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
                        raise DatasetFileTypeException(f"File exceeds maximum size of {settings.MAX_UPLOAD_SIZE_MB}MB.")
                    output = encrypt_chunk(aesgcm, chunk, seq, is_last=False) if aesgcm else chunk
                    await enc_file.write(output)
                    seq += 1
                if aesgcm:
                    # Empty sentinel marks a complete encrypted stream so truncation is detectable.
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
        encryption_token: str | None,
        task_id: str,
    ) -> None:
        """Builds and dispatches the process -> anonymize chain, threading task_id to both steps."""
        from app.tasks.dataset import anonymize_and_persist_task, process_dataset_task

        queue_name, routing_key = self._get_queue_config(file_size_mb)

        anonymization_chain = chain(
            process_dataset_task.s(dataset_id, temp_path, encryption_token, task_id, encryption_token is not None).set(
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

    async def _submit_anonymization_on_uploaded(
        self,
        dataset_id: int,
        columns: list[str],
        method: str,
        params: dict,
        canonical_path: str,
        user,
        task_id: str,
        timing: JobTiming,
    ) -> dict:
        """Dispatch standalone anonymization for an already-UPLOADED dataset."""
        file_size_mb = os.path.getsize(canonical_path) / (1024 * 1024) if os.path.exists(canonical_path) else 0
        timing.data["input_size_bytes"] = round(file_size_mb * 1024 * 1024)
        timing.data["queued_at"] = utc_now()

        dataset = await self.dataset_service.get_dataset(dataset_id, user)

        upload_job = await self.dataset_service.task_repository.get_latest_successful_by_dataset(dataset_id, "upload")
        if upload_job:
            timing.data["source_upload_job_id"] = upload_job.task_id
        try:
            await self.dataset_service.task_repository.create(
                BackgroundTask(
                    task_id=task_id,
                    task_type=TaskType.ANONYMIZATION.value,
                    status=TaskStatus.PENDING.value,
                    meta_data={
                        "dataset_id": dataset_id,
                        "operation": "anonymization",
                        "user_id": user.id,
                        "method": method,
                        "columns": columns,
                        "file_size_mb": round(file_size_mb, 2),
                        "progress": 0,
                        "stage": "queued",
                        "params": params,
                        "timing": timing.data,
                    },
                )
            )
            await self.dataset_service.repository.db.commit()
        except Exception as e:
            logger.error(f"Dataset {dataset_id}: Failed to persist BackgroundTask: {e}", exc_info=True)
            raise InternalServerException("Could not enqueue anonymization. Please try again.") from e

        try:
            self._dispatch_standalone_anonymization(
                dataset_id=dataset_id,
                canonical_path=canonical_path,
                columns=columns,
                method=method,
                params=params,
                file_size_mb=file_size_mb,
                task_id=task_id,
            )

            self.dataset_service.repository.db.expire(dataset)
            dataset = await self.dataset_service.get_dataset_for_update(dataset_id, user)
            if dataset.status != DatasetStatus.PROCESSED:
                dataset.status = DatasetStatus.PROCESSING
            await self.dataset_service.repository.db.commit()
        except Exception as e:
            await self._mark_task_failed(task_id, "Could not enqueue anonymization.")
            logger.error(f"Dataset {dataset_id}: Failed to dispatch standalone anonymization {e}")
            raise InternalServerException("Could not enqueue anonymization. Please try again.") from e

        return {
            "status": TaskStatus.PROCESSING.value,
            "task_id": task_id,
            "message": f"Anonymization queued for UPLOADED dataset ({file_size_mb:.2f}MB).",
        }

    def _dispatch_standalone_upload(
        self,
        dataset_id: int,
        temp_path: str,
        encryption_token: str | None,
        file_size_mb: float,
        task_id: str,
    ) -> None:
        """Dispatch process_dataset_task standalone (no chain)."""
        from app.tasks.dataset import process_dataset_task

        queue_name, routing_key = self._get_queue_config(file_size_mb)

        process_dataset_task.apply_async(
            kwargs={
                "dataset_id": dataset_id,
                "temp_path": temp_path,
                "encryption_token": encryption_token,
                "task_id": task_id,
                "standalone": True,
                "encrypted": encryption_token is not None,
            },
            queue=queue_name,
            routing_key=routing_key,
        )
        logger.info(f"Dataset {dataset_id}: standalone upload dispatched [queue={queue_name}, task_id={task_id}]")

    def _dispatch_standalone_anonymization(
        self,
        dataset_id: int,
        canonical_path: str,
        columns: list[str],
        method: str,
        params: dict,
        file_size_mb: float,
        task_id: str,
    ) -> None:
        """Dispatch anonymize_and_persist_task standalone (reads from Parquet)."""
        from app.tasks.dataset import anonymize_and_persist_task

        queue_name, routing_key = self._get_queue_config(file_size_mb)

        anonymize_and_persist_task.apply_async(
            kwargs={
                "dataset_id": dataset_id,
                "columns": columns,
                "method": method,
                "params": params,
                "canonical_path": canonical_path,
                "task_id": task_id,
            },
            queue=queue_name,
            routing_key=routing_key,
        )
        logger.info(
            f"Dataset {dataset_id}: standalone anonymization dispatched "
            f"[method={method}, queue={queue_name}, task_id={task_id}]"
        )

    async def submit_guided_anonymization(self, dataset_id: int, request: AnonymizeWithProfileRequest, user) -> dict:
        task_id = str(uuid.uuid4())
        timing = JobTiming(task_id, dataset_id)
        timing.data["algorithm"] = "differential_privacy"
        with timing.phase("validation_parsing"):
            # get_dataset is read-only (no ownership check) and would let any
            # authenticated user queue worker tasks on someone else's dataset.
            dataset = await self.dataset_service.get_dataset_for_update(dataset_id, user)
            if dataset.status != DatasetStatus.UPLOADED:
                raise ValidationException("Dataset must be in UPLOADED status to run guided anonymization.")
            if not dataset.canonical_path:
                raise ValidationException("Dataset has no raw file to anonymize. Upload a file first.")

            profile = await self.dataset_service.repository.db.get(PrivacyProfile, request.profile_id)
            if not profile:
                raise ValidationException(f"Privacy profile {request.profile_id} not found.")
            if not profile.is_builtin or not profile.is_active:
                raise ValidationException(f"Privacy profile {request.profile_id} is not an active built-in profile.")

            self.validate_config(request.columns, "differential_privacy", profile.strategy_params)
            timing.data["params"] = profile.strategy_params
            upload_job = await self.dataset_service.task_repository.get_latest_successful_by_dataset(
                dataset_id, "upload"
            )
            if upload_job:
                timing.data["source_upload_job_id"] = upload_job.task_id

            file_size_mb = (
                os.path.getsize(dataset.canonical_path) / (1024 * 1024) if os.path.exists(dataset.canonical_path) else 0
            )
            timing.data["input_size_bytes"] = round(file_size_mb * 1024 * 1024)

        timing.data["queued_at"] = utc_now()

        await self.dataset_service.task_repository.create(
            BackgroundTask(
                task_id=task_id,
                task_type=TaskType.ANONYMIZATION.value,
                status=TaskStatus.PENDING.value,
                meta_data={
                    "dataset_id": dataset_id,
                    "operation": "anonymization",
                    "user_id": user.id,
                    "profile_id": profile.id,
                    "columns": request.columns,
                    "file_size_mb": round(file_size_mb, 2),
                    "progress": 0,
                    "stage": "queued",
                    "timing": timing.data,
                },
            )
        )
        await self.dataset_service.repository.db.commit()

        # 4. Dispatch the task using the only strategy defined by the PR for profiles
        try:
            self._dispatch_standalone_anonymization(
                dataset_id=dataset_id,
                canonical_path=dataset.canonical_path,
                columns=request.columns,
                method="differential_privacy",
                params=profile.strategy_params,
                file_size_mb=file_size_mb,
                task_id=task_id,
            )

            # Update the dataset to show that it is being processed
            dataset.status = DatasetStatus.PROCESSING
            await self.dataset_service.repository.db.commit()

        except Exception as e:
            await self._mark_task_failed(task_id, "Could not enqueue guided anonymization.")
            raise InternalServerException("Could not enqueue guided anonymization. Please try again.") from e

        return {
            "status": TaskStatus.PROCESSING.value,
            "task_id": task_id,
            "message": f"Guided anonymization queued for UPLOADED dataset ({file_size_mb:.2f}MB).",
        }
