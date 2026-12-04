from contextlib import asynccontextmanager

import anyio
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.v1.routes import router as v1_router
from app.core.config import settings
from app.core.exception_handlers import register_exception_handlers
from app.core.http_client import http_client
from app.core.middleware import register_middlewares


@asynccontextmanager
async def lifespan(app: FastAPI):
    def create_dirs():
        settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        settings.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    await anyio.to_thread.run_sync(create_dirs)
    yield
    await http_client.close_client()


app = FastAPI(
    title=settings.PROJECT_NAME,
    description="FRIDA API Swagger",
    version="1.0.0",
    debug=settings.DEBUG,
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    openapi_url="/openapi.json" if settings.DEBUG else None,
    swagger_ui_parameters={
        "persistAuthorization": True,
    },
    lifespan=lifespan,
)

register_middlewares(app)
app.mount("/static", StaticFiles(directory=settings.STATIC_DIR, check_dir=False), name="static")

register_exception_handlers(app)

app.include_router(v1_router, prefix=settings.API_V1_STR)
