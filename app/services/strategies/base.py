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