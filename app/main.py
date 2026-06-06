from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager
from app.core.http_client import http_client
import anyio

from app.core.config import settings
from app.api.v1.routes import router as v1_router
from app.core.exception_handlers import register_exception_handlers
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
    swagger_ui_parameters={
        "persistAuthorization": True,
    },
    lifespan=lifespan
)

register_middlewares(app)
app.mount("/static", StaticFiles(directory=settings.STATIC_DIR, check_dir=False), name="static")

register_exception_handlers(app)

app.include_router(v1_router, prefix=settings.API_V1_STR)