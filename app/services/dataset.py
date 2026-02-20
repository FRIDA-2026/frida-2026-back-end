from fastapi import HTTPException, status
from app.repositories.dataset import DatasetRepository

class DatasetService:
    def __init__(self, repository: DatasetRepository):
        self.repository = repository