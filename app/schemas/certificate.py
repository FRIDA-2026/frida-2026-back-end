from pydantic import BaseModel, ConfigDict
from typing import Optional
from datetime import datetime
from enum import Enum
import uuid

# ==========================================
# ENUMS (Espelhando a task do Kaynan)
# ==========================================
class CertificateType(str, Enum):
    ANONYMIZATION = "anonymization"
    COMPLIANCE = "compliance"

class CertificateStatus(str, Enum):
    PROCESSING = "PROCESSING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"

# ==========================================
# BASE SCHEMA
# ==========================================
class CertificateBase(BaseModel):
    dataset_id: int 
    dataset_name: str
    certificate_type: CertificateType
    algorithm: Optional[str] = None
    status: CertificateStatus = CertificateStatus.PROCESSING

# ==========================================
# RESPONSE SCHEMA (O que a API devolve)
# ==========================================
class CertificateResponse(CertificateBase):
    id: uuid.UUID
    execution_timestamp: Optional[datetime] = None
    hash_sha256: Optional[str] = None
    certificate_identifier: uuid.UUID
    pdf_path: Optional[str] = None
    created_at: datetime
    
    # Obrigatório para converter modelos do SQLAlchemy para JSON
    model_config = ConfigDict(from_attributes=True)