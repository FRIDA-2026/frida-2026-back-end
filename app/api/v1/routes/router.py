from fastapi import APIRouter
from app.api.v1.routes import health, users, auth, datasets

router = APIRouter()

router.include_router(health.router,prefix="/health", tags=["Health"]) 
router.include_router(users.router,prefix="/users", tags=["Users"])
router.include_router(auth.router,prefix="/auth", tags=["Auth"])
router.include_router(datasets.router,prefix="/datasets", tags=["Datasets"])