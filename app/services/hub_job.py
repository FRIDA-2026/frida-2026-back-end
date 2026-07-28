import io
import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path

import anyio
import polars as pl

from app.core.config import settings
from app.core.encryption import generate_and_store_key
from app.core.exceptions import (
    InternalServerException,
    PermissionDeniedException,
    ValidationException,
)
from app.models.dataset import Dataset, DatasetStatus
from app.models.hub_job import HubBatchStatus, HubJob, HubJobStatus
from app.models.peer import Peer
from app.schemas.hub_job import HubBatchConfig, HubBatchPayload, HubJobResponse
from app.services.dataset import DatasetService
from app.services.file_storage import remove_file, save_encrypted_temp_file, validate_csv_file
from app.services.strategies import MaskingRegistry, MaskingStrategy

logger = logging.getLogger(__name__)


class HubJobService:
    def __init__(
        self,
        hub_job_repository,
        hub_batch_repository,
        dataset_service: DatasetService,
    ):
        self.hub_job_repository = hub_job_repository
        self.hub_batch_repository = hub_batch_repository
        self.dataset_service = dataset_service

    async def create_job(
        self,
        file,
        dataset_id: int,
        columns: list[str],
        method: str,
        params: dict,
        constraints: dict,
        current_user,
    ) -> HubJobResponse:
        dataset = await self.dataset_service.get_dataset_for_update(dataset_id, current_user)

        validate_csv_file(file)

        strategy_cls = MaskingRegistry.get(method)
        if not issubclass(strategy_cls, MaskingStrategy):
            raise ValidationException("Hub jobs only support column-level (local) strategies for now")

        if not columns:
            raise ValidationException("At least one column must be selected")

        encryption_token = str(uuid.uuid4())
        key = await generate_and_store_key(encryption_token)

        temp_path, file_size_mb = await save_encrypted_temp_file(file, key)

        job = HubJob(
            dataset_id=dataset_id,
            owner_user_id=current_user.id,
            method=method,
            params=params,
            columns=columns,
            constraints=constraints,
            status=HubJobStatus.PENDING,
            encryption_token=encryption_token,
            raw_file_path=temp_path,
            meta_data={"file_size_mb": round(file_size_mb, 2), "stage": "queued"},
        )
        await self.hub_job_repository.create(job)
        await self.hub_job_repository.db.commit()
        await self.hub_job_repository.db.refresh(job)

        dataset = await self.dataset_service.get_dataset_for_update(dataset_id, current_user)
        dataset.status = DatasetStatus.PROCESSING
        await self.dataset_service.repository.db.commit()

        from app.tasks.hub_job import hub_split_batches_task

        hub_split_batches_task.delay(job.id, temp_path, encryption_token, file_size_mb)

        return HubJobResponse.model_validate(job)

    async def get_next_batch_for_peer(self, peer: Peer) -> HubBatchPayload | None:
        expired = await self.hub_batch_repository.get_expired_assigned_batches()
        for expired_batch in expired:
            expired_batch.status = HubBatchStatus.PENDING
            expired_batch.assigned_peer_id = None
            expired_batch.assigned_at = None
        if expired:
            await self.hub_batch_repository.db.commit()

        batch = await self.hub_batch_repository.get_assigned_batch(peer.id)
        if not batch:
            batch = await self.hub_batch_repository.acquire_next_pending_batch()
            if not batch:
                return None
            # ponytail: constraint enforcement (region, tier, whitelist) deferred to a later phase.
            batch.status = HubBatchStatus.ASSIGNED
            batch.assigned_peer_id = peer.id
            batch.assigned_at = datetime.now(UTC)
            await self.hub_batch_repository.db.commit()

        csv_content = await self._read_batch_csv(batch.raw_file_path)
        return HubBatchPayload(
            batch_id=batch.id,
            job_id=batch.job_id,
            sequence_number=batch.sequence_number,
            config=HubBatchConfig(
                method=batch.job.method,
                params=batch.job.params,
                columns=batch.job.columns,
            ),
            csv=csv_content,
        )

    async def submit_batch_result(
        self,
        batch_id: int,
        result_csv: str,
        peer: Peer,
    ) -> None:
        batch = await self.hub_batch_repository.get_by_id_with_job(batch_id)
        if not batch or batch.assigned_peer_id != peer.id or batch.status != HubBatchStatus.ASSIGNED:
            raise PermissionDeniedException("Batch not assigned to this peer")

        try:
            self._validate_batch_result(batch.raw_file_path, result_csv, batch.job.columns)
        except ValidationException:
            batch.retries += 1
            if batch.retries >= 2:
                batch.status = HubBatchStatus.FAILED
                batch.job.status = HubJobStatus.FAILED
            else:
                batch.status = HubBatchStatus.PENDING
                batch.assigned_peer_id = None
            await self.hub_batch_repository.db.commit()
            raise

        result_dir = Path(settings.TEMP_DIR) / "hub_jobs" / str(batch.job_id) / "results"
        await anyio.to_thread.run_sync(lambda: result_dir.mkdir(parents=True, exist_ok=True))
        result_path = result_dir / f"result_{batch.sequence_number:06d}.csv"
        async with await anyio.open_file(result_path, "w", encoding="utf-8") as f:
            await f.write(result_csv)

        batch.status = HubBatchStatus.COMPLETED
        batch.result_file_path = str(result_path)
        batch.job.completed_batches += 1
        await self.hub_batch_repository.db.commit()

        if batch.job.completed_batches >= batch.job.total_batches:
            await self._bind_job_results(batch.job)

    def _validate_batch_result(self, raw_path: str, result_csv: str, columns: list[str]) -> None:
        raw_df = pl.read_csv(raw_path)
        result_df = pl.read_csv(io.StringIO(result_csv))

        if list(raw_df.columns) != list(result_df.columns):
            raise ValidationException("Result schema does not match raw batch schema")

        if len(raw_df) == 0:
            return

        for col in columns:
            if col not in raw_df.columns:
                raise ValidationException(f"Target column {col} not found in raw batch")
            sample_size = min(10, len(raw_df))
            if (raw_df[col].head(sample_size) == result_df[col].head(sample_size)).all():
                raise ValidationException(f"Column {col} appears unmodified")

    async def _bind_job_results(self, job: HubJob) -> None:
        batches = await self.hub_batch_repository.get_batches_by_job(job.id)
        completed = [b for b in batches if b.status == HubBatchStatus.COMPLETED]
        if len(completed) != job.total_batches:
            return

        output_path = Path(settings.PROCESSED_DIR) / f"hub_job_{job.id}_anonymized.csv"
        await anyio.to_thread.run_sync(lambda: output_path.parent.mkdir(parents=True, exist_ok=True))
        await anyio.to_thread.run_sync(
            _concatenate_result_csvs,
            [b.result_file_path for b in completed],
            str(output_path),
        )

        job.status = HubJobStatus.AWAITING_ACCEPTANCE
        job.output_file_path = str(output_path)

        dataset = await self.dataset_service.repository.db.get(Dataset, job.dataset_id)
        if dataset is None:
            raise InternalServerException("Dataset not found for hub job")
        dataset.status = DatasetStatus.AWAITING_ACCEPTANCE
        dataset.file_path = str(output_path)
        dataset.anonymization_algorithm = job.method
        await self.dataset_service.repository.db.commit()

    async def accept_job(self, job_id: int, current_user) -> HubJobResponse:
        job = await self.hub_job_repository.get_by_id(job_id)
        if not job or job.owner_user_id != current_user.id:
            raise PermissionDeniedException("Only the job owner can accept the result")

        if job.status != HubJobStatus.AWAITING_ACCEPTANCE:
            raise ValidationException("Job is not awaiting acceptance")

        batches = await self.hub_batch_repository.get_batches_by_job(job.id)
        for batch in batches:
            if batch.raw_file_path:
                await remove_file(batch.raw_file_path)

        dataset = await self.dataset_service.get_dataset_for_update(job.dataset_id, current_user)
        dataset.status = DatasetStatus.PROCESSED
        await self.dataset_service.repository.db.commit()

        from app.tasks.certificate import generate_certificate_task

        generate_certificate_task.delay(job.dataset_id)

        job.status = HubJobStatus.COMPLETED
        await self.hub_job_repository.db.commit()
        await self.hub_job_repository.db.refresh(job)
        return HubJobResponse.model_validate(job)

    async def discard_job(self, job_id: int, current_user) -> None:
        job = await self.hub_job_repository.get_by_id(job_id)
        if not job or job.owner_user_id != current_user.id:
            raise PermissionDeniedException("Only the job owner can discard the result")

        if job.status != HubJobStatus.AWAITING_ACCEPTANCE:
            raise ValidationException("Job can only be discarded while awaiting acceptance")

        batches = await self.hub_batch_repository.get_batches_by_job(job.id)
        for batch in batches:
            if batch.raw_file_path:
                await remove_file(batch.raw_file_path)
            if batch.result_file_path:
                await remove_file(batch.result_file_path)

        if job.output_file_path:
            await remove_file(job.output_file_path)

        dataset = await self.dataset_service.get_dataset_for_update(job.dataset_id, current_user)
        dataset.status = DatasetStatus.METADATA_ONLY
        dataset.file_path = None
        dataset.anonymization_algorithm = None
        await self.dataset_service.repository.db.commit()

        job.status = HubJobStatus.CANCELLED
        await self.hub_job_repository.db.commit()

    async def cancel_job(self, job_id: int, current_user) -> None:
        job = await self.hub_job_repository.get_by_id(job_id)
        if not job or job.owner_user_id != current_user.id:
            raise PermissionDeniedException("Only the job owner can cancel the job")

        if job.status not in {HubJobStatus.PENDING, HubJobStatus.PROCESSING}:
            raise ValidationException("Job can only be cancelled while pending or processing")

        batches = await self.hub_batch_repository.get_batches_by_job(job.id)
        for batch in batches:
            if batch.raw_file_path:
                await remove_file(batch.raw_file_path)
            if batch.result_file_path:
                await remove_file(batch.result_file_path)
            batch.status = HubBatchStatus.FAILED

        dataset = await self.dataset_service.get_dataset_for_update(job.dataset_id, current_user)
        dataset.status = DatasetStatus.METADATA_ONLY
        dataset.file_path = None
        dataset.anonymization_algorithm = None
        await self.dataset_service.repository.db.commit()

        job.status = HubJobStatus.CANCELLED
        await self.hub_job_repository.db.commit()

    async def auto_accept_job(self, job_id: int) -> None:
        job = await self.hub_job_repository.get_by_id(job_id)
        if not job or job.status != HubJobStatus.AWAITING_ACCEPTANCE:
            return

        batches = await self.hub_batch_repository.get_batches_by_job(job.id)
        for batch in batches:
            if batch.raw_file_path:
                await remove_file(batch.raw_file_path)

        dataset = await self.dataset_service.repository.db.get(Dataset, job.dataset_id)
        if dataset is not None:
            dataset.status = DatasetStatus.PROCESSED
            await self.dataset_service.repository.db.commit()

        from app.tasks.certificate import generate_certificate_task

        generate_certificate_task.delay(job.dataset_id)

        job.status = HubJobStatus.COMPLETED
        await self.hub_job_repository.db.commit()

    async def _read_batch_csv(self, path: str) -> str:
        async with await anyio.open_file(path, "r", encoding="utf-8") as f:
            return await f.read()


def _concatenate_result_csvs(result_paths: list[str], output_path: str) -> None:
    dfs = [pl.read_csv(path) for path in result_paths]
    pl.concat(dfs).write_csv(output_path)
