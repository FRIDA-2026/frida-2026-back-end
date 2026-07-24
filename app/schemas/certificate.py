from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.certificate import CertificateStatus, CertificateType


class CertificateResponse(BaseModel):
    id: int
    certificate_identifier: str

    dataset_id: int | None = None
    dataset_name: str
    algorithm: str | None = None

    certificate_type: CertificateType
    status: CertificateStatus

    hash_sha256: str
    execution_timestamp: datetime
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CertificateSummaryResponse(BaseModel):
    """Versão enxuta do certificado para ser exibida dentro do grupo do dataset."""

    id: int
    certificate_identifier: str
    certificate_type: CertificateType
    status: CertificateStatus
    execution_timestamp: datetime
    hash_sha256: str

    model_config = ConfigDict(from_attributes=True)


class DatasetCertificatesResponse(BaseModel):
    """Representa um grupo contendo o dataset e seus respectivos certificados."""

    dataset_id: int | None = None
    dataset_name: str
    dataset_keywords: list[str] = []
    dataset_algorithm: str | None = None

    anonymization_certificate: CertificateSummaryResponse | None = None
    deletion_certificate: CertificateSummaryResponse | None = None

    model_config = ConfigDict(from_attributes=True)
