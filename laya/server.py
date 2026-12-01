"""
FastAPI HTTP server for Laya Anonymization Decision Engine.

Provides endpoints:
  - GET  /health
  - POST /v1/anonymization/decide-column
  - POST /v1/anonymization/evaluate-dataset
"""

import logging
import os
from contextlib import asynccontextmanager
from secrets import compare_digest
from typing import Any

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from src.predictor import AnonymizationDecider

logger = logging.getLogger(__name__)

# Global decider instance
decider: AnonymizationDecider | None = None


def get_decider() -> AnonymizationDecider:
    global decider
    if decider is None:
        calib_dir = os.getenv("CALIBRATION_DIR", "models/vega_anonymizer_calibration")
        decider = AnonymizationDecider(calibration_dir=calib_dir)
    return decider


def get_calibrated_decider() -> AnonymizationDecider:
    current_decider = get_decider()
    if not current_decider.calibration_loaded:
        raise HTTPException(status_code=503, detail="Anonymization model calibration is unavailable.")
    return current_decider


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_decider()
    yield


app = FastAPI(
    title="Laya Column Anonymization Decision Engine",
    description="Multilingual (PT/EN) non-autoregressive decision engine for PII and column anonymization.",
    version="1.0.0",
    lifespan=lifespan,
)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, _error: RequestValidationError) -> JSONResponse:
    return JSONResponse({"detail": "Invalid request body."}, status_code=422)


def verify_api_key(x_api_key: str | None = Header(None)) -> None:
    required_key = os.getenv("LAYA_API_KEY", "")
    if not required_key.strip():
        raise HTTPException(status_code=503, detail="Inference service is unavailable.")
    if x_api_key is None or not compare_digest(x_api_key.encode(), required_key.encode()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing X-API-Key header.")


class ColumnDecideRequest(BaseModel):
    dataset: dict[str, Any] = Field(
        ..., description="Dataset metadata (dataset_name, domain, purpose, num_rows, num_cols)"
    )
    column: dict[str, Any] = Field(..., description="Column metadata, statistics, detectors")
    threshold: float | None = Field(0.5, ge=0.0, le=1.0, description="Decision threshold for score_float")
    drop_semantic_type: bool | None = Field(False, description="Whether to drop semantic_type from column state")


class DatasetEvaluateRequest(BaseModel):
    dataset_id: str | None = Field(None, description="Dataset identifier")
    dataset_name: str | None = Field(None, description="Dataset name")
    domain: str | None = Field(None, description="Business domain")
    purpose: str | None = Field(None, description="Dataset usage purpose")
    num_rows: int | None = Field(None, description="Number of rows")
    num_cols: int | None = Field(None, description="Number of columns")
    columns: list[dict[str, Any]] = Field(..., description="List of columns metadata")
    threshold: float | None = Field(0.5, ge=0.0, le=1.0, description="Decision threshold")
    drop_semantic_type: bool | None = Field(False, description="Whether to drop semantic_type")


@app.get("/health", tags=["Monitoring"])
def health_check() -> JSONResponse:
    current_decider = get_decider()
    ready = current_decider.calibration_loaded and bool(os.getenv("LAYA_API_KEY", "").strip())
    payload = {
        "status": "healthy" if ready else "degraded",
        "service": "laya-anonymization-decider",
        "calibration_loaded": current_decider.calibration_loaded,
    }
    return JSONResponse(payload, status_code=200 if ready else 503)


@app.post("/v1/anonymization/decide-column", tags=["Anonymization"], dependencies=[Depends(verify_api_key)])
def decide_column(request: ColumnDecideRequest) -> dict[str, Any]:
    current_decider = get_calibrated_decider()
    try:
        return current_decider.predict_column(
            dataset_meta=request.dataset,
            column_data=request.column,
            threshold=request.threshold,
            drop_semantic_type=request.drop_semantic_type or False,
        )
    except Exception as exc:
        logger.error("Laya inference failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Inference failed.") from None


@app.post("/v1/anonymization/evaluate-dataset", tags=["Anonymization"], dependencies=[Depends(verify_api_key)])
def evaluate_dataset(request: DatasetEvaluateRequest) -> dict[str, Any]:
    current_decider = get_calibrated_decider()
    try:
        payload = request.model_dump()
        return current_decider.predict_dataset(
            dataset_payload=payload,
            threshold=request.threshold,
            drop_semantic_type=request.drop_semantic_type or False,
        )
    except Exception as exc:
        logger.error("Laya inference failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Inference failed.") from None


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    host = os.getenv("HOST", "0.0.0.0")
    uvicorn.run("server:app", host=host, port=port, reload=False)
