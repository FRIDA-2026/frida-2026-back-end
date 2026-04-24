from typing import Annotated
from fastapi import Depends

from .repositories import UserRepositoryDep
from .repositories import DatasetRepositoryDep
from app.services.auth import AuthService
from app.services.user import UserService
from app.services.dataset import DatasetService
from app.services.anonymization import AnonymizationService


def get_auth_service(user_repository: UserRepositoryDep) -> AuthService:
    return AuthService(user_repository)


def get_user_service(user_repository: UserRepositoryDep) -> UserService:
    return UserService(user_repository)


def get_dataset_service(dataset_repository: DatasetRepositoryDep) -> DatasetService:
    return DatasetService(dataset_repository)

def get_anonymization_service(
    dataset_repository: DatasetRepositoryDep,
    dataset_service: Annotated[DatasetService, Depends(get_dataset_service)]
) -> AnonymizationService:
    return AnonymizationService(dataset_repository, dataset_service)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]
UserServiceDep = Annotated[UserService, Depends(get_user_service)]
DatasetServiceDep = Annotated[DatasetService, Depends(get_dataset_service)]
AnonymizationServiceDep = Annotated[AnonymizationService, Depends(get_anonymization_service)]