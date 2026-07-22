from fastapi import APIRouter

from app.api.v1.routes import health, users, auth, datasets, anonymization, tasks, certificates
from app.core.config import settings
from app.api.v1.routes.debug import router as debug_router

router = APIRouter()

router.include_router(health.router, prefix="/health", tags=["Health"]) 
router.include_router(users.router, prefix="/users", tags=["Users"])
router.include_router(auth.router, prefix="/auth", tags=["Auth"])
router.include_router(datasets.router, prefix="/datasets", tags=["Datasets"])
router.include_router(anonymization.router, prefix="/anonymization", tags=["Anonymization"])
router.include_router(tasks.router, prefix="/tasks", tags=["Tasks"])
router.include_router(certificates.router, prefix="/certificates", tags=["Certificates"])
if settings.DEBUG:
    router.include_router(debug_router, prefix="/debug", tags=["Debug"])