from typing import Annotated

from fastapi import Depends

from app.repositories.background_task import BackgroundTaskRepository
from app.repositories.certificate import CertificateRepository
from app.repositories.dataset import DatasetRepository
from app.repositories.hub_batch import HubBatchRepository
from app.repositories.hub_job import HubJobRepository
from app.repositories.peer import PeerRepository
from app.repositories.user import UserRepository
from app.services.anonymization import AnonymizationService
from app.services.auth import AuthService
from app.services.background_task import TaskService
from app.services.certificate import CertificateService
from app.services.dataset import DatasetService
from app.services.hub_job import HubJobService
from app.services.peer import PeerService
from app.services.user import UserService

from .database import SessionDep


def get_auth_service(session: SessionDep) -> AuthService:
    return AuthService(UserRepository(session))


def get_user_service(session: SessionDep) -> UserService:
    return UserService(UserRepository(session))


def get_dataset_service(session: SessionDep) -> DatasetService:
    return DatasetService(DatasetRepository(session), BackgroundTaskRepository(session))


def get_anonymization_service(
    session: SessionDep,
    dataset_service: Annotated[DatasetService, Depends(get_dataset_service)],
) -> AnonymizationService:
    return AnonymizationService(DatasetRepository(session), dataset_service)


def get_task_service(session: SessionDep) -> TaskService:
    return TaskService(BackgroundTaskRepository(session))


def get_certificate_service(session: SessionDep) -> CertificateService:
    repository = CertificateRepository(session)
    return CertificateService(repository)


def get_peer_service(session: SessionDep) -> PeerService:
    return PeerService(PeerRepository(session), UserRepository(session))


def get_hub_job_service(
    session: SessionDep,
    dataset_service: Annotated[DatasetService, Depends(get_dataset_service)],
) -> HubJobService:
    return HubJobService(
        HubJobRepository(session),
        HubBatchRepository(session),
        dataset_service,
    )


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]
UserServiceDep = Annotated[UserService, Depends(get_user_service)]
DatasetServiceDep = Annotated[DatasetService, Depends(get_dataset_service)]
AnonymizationServiceDep = Annotated[AnonymizationService, Depends(get_anonymization_service)]
TaskServiceDep = Annotated[TaskService, Depends(get_task_service)]
CertificateServiceDep = Annotated[CertificateService, Depends(get_certificate_service)]
PeerServiceDep = Annotated[PeerService, Depends(get_peer_service)]
HubJobServiceDep = Annotated[HubJobService, Depends(get_hub_job_service)]
