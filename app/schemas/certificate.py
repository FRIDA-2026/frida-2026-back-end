from pydantic import BaseModel, ConfigDict
from datetime import datetime
from typing import Optional

# Importando do model recém-arrumado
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