import uuid
from datetime import datetime, timezone
from typing import Optional, List, Tuple

from app.schemas.pagination import QueryOptions


from app.models.certificate import CertificateType, CertificateStatus

# ==========================================
# MODELOS FAKES (Simulam o SQLAlchemy)
# ==========================================
class FakeDataset:
    def __init__(self, uploaded_by_user_id: int):
        self.uploaded_by_user_id = uploaded_by_user_id

class FakeCertificate:
    def __init__(
        self, id: int, dataset_id: int, dataset_name: str, certificate_type: CertificateType,
        uploaded_by_user_id: int, algorithm: Optional[str] = None
    ):
        self.id = id
        self.dataset_id = dataset_id
        self.dataset_name = dataset_name
        self.certificate_type = certificate_type
        self.algorithm = algorithm
        self.status = CertificateStatus.COMPLETED 
        self.execution_timestamp = datetime.now(timezone.utc)
        self.certificate_identifier = str(uuid.uuid4())
        self.hash_sha256 = f"sha256_{self.certificate_identifier}"
        self.created_at = datetime.now(timezone.utc)
        self.updated_at = datetime.now(timezone.utc)
        self.dataset = FakeDataset(uploaded_by_user_id)
        
        self.pdf_path = f"/tmp/certificate_{self.id}.pdf"
        with open(self.pdf_path, "w") as f:
            f.write("%PDF-1.4 Dummy FRIDA Certificate Content")


MOCK_DB: List[FakeCertificate] = [
    FakeCertificate(1, 101, "Health Survey 2026", CertificateType.ANONYMIZATION, 1, "k-anonymity"),
    FakeCertificate(2, 102, "Financial Clean Export", CertificateType.DELETION, 1),
    FakeCertificate(3, 103, "Secret Government Data", CertificateType.ANONYMIZATION, 2, "differential-privacy"),
]

# ==========================================
# REPOSITÓRIO FAKE (Imitando o BaseRepository)
# ==========================================
class CertificateRepository:
    def __init__(self, db):
        self.db = db

    async def list(self, options: QueryOptions) -> Tuple[int, List[FakeCertificate]]:
        query = MOCK_DB

        user_id = options.filters.get("uploaded_by_user_id")
        if user_id:
            query = [c for c in query if c.dataset.uploaded_by_user_id == user_id]

        cert_type = options.filters.get("certificate_type")
        if cert_type:
            query = [c for c in query if c.certificate_type == cert_type]

        sort_field = options.sort_by or "created_at"
        reverse = options.order == "desc"
        query.sort(key=lambda x: getattr(x, sort_field, x.created_at), reverse=reverse)

        total = len(query)
        items = query[options.offset : options.offset + options.limit]
        return total, items

    async def get_by_id(self, id: int) -> Optional[FakeCertificate]:

        return next((c for c in MOCK_DB if c.id == id), None)