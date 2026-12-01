import logging
import math
import re
from typing import Any
from unicodedata import combining, normalize

import httpx
import polars as pl
from pydantic import BaseModel, StrictBool, ValidationError

from app.core.config import settings
from app.core.exceptions import DatasetValidationException, InternalServerException
from app.core.http_client import http_client
from app.schemas.dataset.response import ColumnSuggestionResponse

logger = logging.getLogger(__name__)

DETECTOR_KEYS = (
    "cpf",
    "cnpj",
    "cep",
    "email",
    "phone",
    "ssn",
    "zipcode",
    "date",
    "person_name",
    "location",
)

DETECTOR_PATTERNS: dict[str, re.Pattern] = {
    "cpf": re.compile(r"\b(cpf|documento)\b", re.I),
    "cnpj": re.compile(r"\b(cnpj)\b", re.I),
    "cep": re.compile(r"\b(cep)\b", re.I),
    "email": re.compile(r"\b(email|e-?mail)\b", re.I),
    "phone": re.compile(r"\b(telefone|phone|celular|fone)\b", re.I),
    "ssn": re.compile(r"\b(ssn|social security)\b", re.I),
    "zipcode": re.compile(r"\b(zip|zipcode|postal)\b", re.I),
    "date": re.compile(r"\b(data|date|nascimento|birth)\b", re.I),
    "person_name": re.compile(r"\b(nome|name|sobrenome|surname)\b", re.I),
    "location": re.compile(r"\b(endere[cç]o|address|cidade|city|estado|state|pa[ií]s|country)\b", re.I),
}

# Structural regexes applied to sample values (complement the text detectors).
CPF_VALUE_RE = re.compile(r"^\d{3}\.?\d{3}\.?\d{3}-?\d{2}$")
CNPJ_VALUE_RE = re.compile(r"^\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}$")
EMAIL_VALUE_RE = re.compile(r"^[\w.+-]+@[\w-]+\.[\w.-]+$")
PHONE_VALUE_RE = re.compile(r"^\+?\d{2}[\s-]?\(?\d{2,3}\)?[\s-]?\d{4,5}[\s-]?\d{4}$")
DATE_VALUE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$|^\d{2}/\d{2}/\d{4}$")


# These headers identify direct personal identifiers without relying on the model score.
DIRECT_IDENTIFIER_HEADERS = {
    "cpf",
    "cpf cliente",
    "cpf do cliente",
    "cpf titular",
    "cpf do titular",
    "cpf paciente",
    "cpf do paciente",
    "cpf funcionario",
    "cpf do funcionario",
    "nome",
    "nome completo",
    "nome cliente",
    "nome do cliente",
    "nome paciente",
    "nome do paciente",
    "nome titular",
    "nome do titular",
    "nome funcionario",
    "nome do funcionario",
    "sobrenome",
    "full name",
    "first name",
    "last name",
    "person name",
}


class LayaColumnDecision(BaseModel):
    column_name: str
    should_anonymize: StrictBool
    route: str = "auto"
    abstain: StrictBool = False
    unbound: StrictBool = False


class LayaDatasetDecision(BaseModel):
    columns_decisions: list[LayaColumnDecision]


def _normalize_header(name: str) -> str:
    decomposed = normalize("NFKD", name.casefold())
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in decomposed if not combining(c))))


def _numeric_statistics(series: pl.Series) -> dict[str, float | None] | None:
    finite = series.cast(pl.Float64).drop_nulls()
    finite = finite.filter(finite.is_finite())
    if finite.is_empty():
        return None

    statistics = {
        "min": finite.min(),
        "p25": finite.quantile(0.25, interpolation="linear"),
        "p50": finite.median(),
        "p75": finite.quantile(0.75, interpolation="linear"),
        "max": finite.max(),
        "mean": finite.mean(),
        "std": finite.std(),
    }
    return {key: value if value is not None and math.isfinite(value) else None for key, value in statistics.items()}


class ColumnSuggestionPredictor:
    """Calls Laya's anonymization decision engine to decide which columns to anonymize."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float | None = None,
    ):
        self.base_url = (base_url or settings.LAYA_API_URL).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.LAYA_API_KEY
        self.timeout = timeout if timeout is not None else settings.LAYA_TIMEOUT_SECONDS

    # ── HTTP ──────────────────────────────────────────────────────
    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        return headers

    # ── Detectors ─────────────────────────────────────────────────
    @staticmethod
    def _detect_from_text(name: str, description: str) -> dict[str, bool]:
        text = f"{_normalize_header(name)} {description.replace('_', ' ')}"
        return {key: bool(DETECTOR_PATTERNS[key].search(text)) for key in DETECTOR_KEYS}

    @staticmethod
    def _detect_from_values(samples: list[str]) -> dict[str, bool]:
        """Best-effort structural detection on up to N sample values."""
        out = dict.fromkeys(DETECTOR_KEYS, False)
        if not samples:
            return out

        for value in samples[:50]:
            if not isinstance(value, str):
                continue
            v = value.strip()
            if not v:
                continue
            if CPF_VALUE_RE.match(v):
                out["cpf"] = True
            if CNPJ_VALUE_RE.match(v):
                out["cnpj"] = True
            if EMAIL_VALUE_RE.match(v):
                out["email"] = True
            if PHONE_VALUE_RE.match(v):
                out["phone"] = True
            if DATE_VALUE_RE.match(v):
                out["date"] = True

        return out

    @staticmethod
    def _merge_detectors(a: dict[str, bool], b: dict[str, bool]) -> dict[str, bool]:
        return {key: bool(a.get(key, False) or b.get(key, False)) for key in DETECTOR_KEYS}

    # ── Features ──────────────────────────────────────────────────
    @staticmethod
    def _compute_column_features(
        df: pl.DataFrame,
        column_name: str,
        description: str,
    ) -> dict[str, Any]:
        """Compute the features using the types and units in the Laya training data."""
        series = df[column_name].drop_nulls()
        total = df.height
        non_null = len(series)
        cardinality = series.n_unique()
        uniqueness_ratio = cardinality / non_null if non_null else 0.0
        null_percentage = 100 * (total - non_null) / total if total else 0.0

        dtype = series.dtype
        if dtype.is_integer():
            data_type, semantic_type = "integer", "numerical"
        elif dtype.is_numeric():
            data_type, semantic_type = "float", "numerical"
        elif dtype == pl.Boolean:
            data_type, semantic_type = "boolean", "categorical"
        elif dtype.is_temporal():
            data_type, semantic_type = "datetime", "date"
        elif dtype in (pl.String, pl.Categorical, pl.Enum):
            data_type, semantic_type = "string", "categorical"
        else:
            data_type, semantic_type = "unknown", None

        text_detectors = ColumnSuggestionPredictor._detect_from_text(column_name, description)
        samples = []
        if data_type in ("string", "integer", "datetime"):
            samples = [str(value) for value in series.head(50)]
        detectors = ColumnSuggestionPredictor._merge_detectors(
            text_detectors, ColumnSuggestionPredictor._detect_from_values(samples)
        )
        if _normalize_header(column_name) in DIRECT_IDENTIFIER_HEADERS:
            semantic_type = "identifier"

        quantiles = _numeric_statistics(series) if dtype.is_numeric() else None

        return {
            "name": column_name,
            "description": description,
            "data_type": data_type,
            "semantic_type": semantic_type,
            "null_percentage": round(null_percentage, 6),
            "cardinality": cardinality,
            "uniqueness_ratio": round(uniqueness_ratio, 6),
            "quantiles": quantiles,
            "detectors": detectors,
        }

    # ── Payload / HTTP call ───────────────────────────────────────
    def _build_payload(
        self,
        dataset_id: int,
        dataset_name: str | None,
        columns_payload: list[dict[str, Any]],
        *,
        num_rows: int,
        num_cols: int,
    ) -> dict[str, Any]:
        return {
            "dataset_id": str(dataset_id),
            "dataset_name": dataset_name,
            "num_rows": num_rows,
            "num_cols": num_cols,
            "columns": columns_payload,
            "threshold": 0.5,
            "drop_semantic_type": False,
        }

    async def predict(
        self,
        dataset_id: int,
        dataset_name: str | None,
        columns: list[tuple[str, str]],
        canonical_path: str,
    ) -> list[ColumnSuggestionResponse]:
        if not columns:
            return []

        # Read parquet once; compute features for the requested columns only.
        df = pl.read_parquet(canonical_path)
        names = {name for name, _ in columns}
        missing = names.difference(df.columns)
        if missing:
            raise DatasetValidationException(f"Unknown dataset columns: {', '.join(sorted(missing))}.")
        if len(names) != len(columns):
            raise DatasetValidationException("Each dataset column must be requested at most once.")

        columns_payload = [self._compute_column_features(df, name, description) for name, description in columns]

        client = await http_client.get_client()
        payload = self._build_payload(dataset_id, dataset_name, columns_payload, num_rows=df.height, num_cols=df.width)
        url = f"{self.base_url}/v1/anonymization/evaluate-dataset"

        try:
            response = await client.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
        except httpx.HTTPError as exc:
            logger.error(f"Laya request failed: {exc}")
            raise InternalServerException("Could not get column suggestions from the anonymization engine.") from exc

        if response.status_code >= 400:
            logger.error("Laya returned HTTP %s", response.status_code)
            raise InternalServerException("Could not get column suggestions from the anonymization engine.")

        try:
            decisions = LayaDatasetDecision.model_validate_json(response.content).columns_decisions
        except ValidationError as exc:
            logger.error("Laya returned an invalid decision response")
            raise InternalServerException("The anonymization engine returned an invalid decision response.") from exc

        by_name = {decision.column_name: decision for decision in decisions}
        if by_name.keys() != names or len(by_name) != len(decisions):
            logger.error("Laya returned missing, unexpected, or duplicate column decisions")
            raise InternalServerException("The anonymization engine returned inconsistent column decisions.")

        return [
            ColumnSuggestionResponse(
                column_name=name,
                should_anonymize=(
                    _normalize_header(name) in DIRECT_IDENTIFIER_HEADERS
                    or decision.should_anonymize
                    or decision.route != "auto"
                    or decision.abstain
                    or decision.unbound
                ),
            )
            for name, decision in ((name, by_name[name]) for name, _ in columns)
        ]
