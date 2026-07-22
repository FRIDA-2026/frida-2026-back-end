from pydantic import BaseModel, ConfigDict
from datetime import datetime
from typing import Optional, List

from app.models.certificate import CertificateType, CertificateStatus

class CertificateResponse(BaseModel):
    id: int
    certificate_identifier: str
    
    dataset_id: Optional[int] = None
    dataset_name: str
    algorithm: Optional[str] = None
    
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
    dataset_id: Optional[int] = None
    dataset_name: str
    dataset_keywords: List[str] = []
    dataset_algorithm: Optional[str] = None
    
    anonymization_certificate: Optional[CertificateSummaryResponse] = None
    deletion_certificate: Optional[CertificateSummaryResponse] = None

    model_config = ConfigDict(from_attributes=True)
