from typing import Annotated
from fastapi import Depends
from .database import SessionDep
from app.repositories.user import UserRepository
from app.repositories.dataset import DatasetRepository

def get_user_repository(session: SessionDep) -> UserRepository:
    return UserRepository(session)


def get_dataset_repository(session: SessionDep) -> DatasetRepository:
    return DatasetRepository(session)


UserRepositoryDep = Annotated[UserRepository, Depends(get_user_repository)]
DatasetRepositoryDep = Annotated[DatasetRepository, Depends(get_dataset_repository)]