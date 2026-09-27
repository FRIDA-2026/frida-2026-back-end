# Set Polars memory cap to prevent OOM on medium datasets.
import os

from celery import Celery
from kombu import Exchange, Queue

from app.core.config import settings
from app.core.logging import configure_pipeline_timing_logging

os.environ.setdefault(
    "POLARS_MAX_MEMORY_MB",
    str(settings.POLARS_MAX_MEMORY_MB),
)

configure_pipeline_timing_logging()

celery_app = Celery(
    "dataset_processor",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["app.tasks.dataset", "app.tasks.cleanup", "app.tasks.certificate"],
)

# Queues and Exchanges
celery_app.conf.task_queues = (
    Queue("small_datasets", Exchange("datasets"), routing_key="dataset.small"),
    Queue("large_datasets", Exchange("datasets"), routing_key="dataset.large"),
    Queue("notifications", Exchange("notifications"), routing_key="notification.email"),
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_always_eager=settings.CELERY_TASK_ALWAYS_EAGER,
    task_eager_propagates=False,
)
