from abc import ABC, abstractmethod
import polars as pl
from typing import Any
import logging
from app.core.exceptions import AlgorithmNotFoundException

logger = logging.getLogger(__name__)

class MaskingRegistry:
    _strategies = {}

    @classmethod
    def register(cls, name: str, strategy_cls):
        cls._strategies[name] = strategy_cls

    @classmethod
    def get(cls, name: str):
        if name not in cls._strategies:
            raise AlgorithmNotFoundException(name)
        return cls._strategies[name]
    
    @classmethod
    def list_all(cls) -> list[dict]:
        return [
            {"name": name, **strategy_cls.metadata}
            for name, strategy_cls in cls._strategies.items()
        ]


def register_strategy(name: str):
    def decorator(cls):
        MaskingRegistry.register(name, cls)
        return cls
    return decorator


class MaskingStrategy(ABC):

    metadata: dict = {}
    params_schema = None

    @abstractmethod
    def apply(self, value: Any) -> Any:
        pass

    def apply_expr(self, col: pl.Expr) -> pl.Expr:
        return col.cast(pl.Utf8).map_elements(self.apply, return_dtype=pl.Utf8)
    
class DatasetMaskingStrategy(ABC):
    """
    Dataset-level strategy, requires the full DataFrame to work correctly.
    """

    metadata: dict = {}
    params_schema = None

    @abstractmethod
    def apply_dataframe(self, df: pl.DataFrame, columns: list[str]) -> pl.DataFrame:
        pass


class StreamableDatasetMaskingStrategy(DatasetMaskingStrategy):
    """
    A dataset-level strategy whose per-row transform is independent once global
    per-column statistics are known. That lets it run in two streaming passes
    instead of loading the whole file into memory: one pass gathers the stats,
    a second perturbs the data batch by batch.

    Subclasses still provide ``apply_dataframe`` (the in-memory path used for
    small files) and add the four streaming hooks below.
    """

    @abstractmethod
    def new_stats_accumulator(self, columns: list[str]) -> Any:
        """Return a fresh, mutable accumulator for the stats pass."""

    @abstractmethod
    def update_stats(self, accumulator: Any, df: pl.DataFrame, columns: list[str]) -> None:
        """Fold one batch DataFrame into the accumulator."""

    @abstractmethod
    def finalize_stats(self, accumulator: Any) -> dict:
        """Turn the accumulator into the per-column stats used by apply_with_stats."""

    @abstractmethod
    def apply_with_stats(self, df: pl.DataFrame, columns: list[str], stats: dict) -> pl.DataFrame:
        """Perturb one batch DataFrame using precomputed global stats."""