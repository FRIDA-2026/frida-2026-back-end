import pathlib
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.api.v1.routes import router as v1_router
from app.core.exception_handlers import register_exception_handlers
from app.core.middleware import register_middlewares

static_path = pathlib.Path(__file__).parent / "static"
upload_path = static_path / "uploads" / "datasets"
upload_path.mkdir(parents=True, exist_ok=True)

app = FastAPI(
    title=settings.PROJECT_NAME,
    description="FRIDA API Swagger",
    version="1.0.0",
    debug=settings.DEBUG,
    swagger_ui_parameters={
        "persistAuthorization": True,
    }
)

register_middlewares(app)
app.mount("/static", StaticFiles(directory=static_path), name="static")

register_exception_handlers(app)

app.include_router(v1_router, prefix=settings.API_V1_STR)