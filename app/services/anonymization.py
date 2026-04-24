import polars as pl
import anyio
import logging
from app.services.strategies.base import MaskingRegistry, MaskingStrategy
from app.schemas.anonymization import MaskingConfig
from app.services.strategies import proportional, structure_aware
from app.core.exceptions import DatasetValidationException, ColumnsNotFoundException, ValidationException
from pydantic import ValidationError as PydanticValidationError
from pathlib import Path
import uuid

logger = logging.getLogger(__name__)

class AnonymizationService:

    def __init__(self, dataset_repository, dataset_service):
        self.dataset_repository = dataset_repository
        self.dataset_service = dataset_service

    @staticmethod
    def get_algorithms() -> list[dict]:
        return MaskingRegistry.list_all()

    async def anonymize(self, dataset_id: int, columns: list[str], method: str, params: dict, user) -> dict:
        config = MaskingConfig(method=method, params=params)
        return await self._anonymize(dataset_id, columns, config, user)
    
    def validate_config(self, columns: list[str], algorithm: str, params: dict) -> None:
        # TODO: 'columns' is currently unused here as column validation might be handled exclusively by the frontend.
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
                        "message": error["msg"]
                    }
                    for error in e.errors()
                ]
            ) from e


    #CORE

    async def _anonymize(self, dataset_id: int, columns: list[str], config: MaskingConfig, user) -> dict:
        dataset = await self.dataset_service.get_dataset(dataset_id, user)
 
        if not dataset.file_path:
            raise DatasetValidationException(message="Dataset file path is missing.")
 
        output_path = self._generate_output_path(dataset.file_path)
 
        await anyio.to_thread.run_sync(
            self._process_csv_streaming,
            dataset.file_path,
            output_path,
            columns,
            config
        )
        #TODO
        return {"output_path": output_path}

    #streaming with polars

    def _process_csv_streaming(self, input_path: str, output_path: str, columns: list[str], config: MaskingConfig):
        lf = pl.scan_csv(input_path, infer_schema=False)
        lf = self._apply_masking(lf, columns, config)
        lf.sink_csv(output_path)

    def _apply_masking(self, lf: pl.LazyFrame, columns: list[str], config: MaskingConfig) -> pl.LazyFrame:
        available_columns = lf.collect_schema().names()
 
        skipped = [col for col in columns if col not in available_columns]
        if skipped:
            raise ColumnsNotFoundException(skipped)
 
        strategy_cls = MaskingRegistry.get(config.method)
        strategy: MaskingStrategy = strategy_cls(**config.params)
 
        expressions = [
            strategy.apply_expr(pl.col(col)).alias(col)
            for col in columns
        ]
 
        return lf.with_columns(expressions)


    def _generate_output_path(self, input_path: str) -> str:
        path = Path(input_path)
        unique_id = uuid.uuid4().hex[:8]
        return str(path.with_stem(f"{path.stem}_anonymized_{unique_id}"))