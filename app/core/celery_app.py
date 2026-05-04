from celery import Celery
from kombu import Queue, Exchange
from app.core.config import settings

celery_app = Celery(
    "dataset_processor",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["app.tasks.dataset"]
)

# Queues and Exchanges
celery_app.conf.task_queues = (
    Queue("small_datasets", Exchange("datasets"), routing_key="dataset.small"),
    Queue("large_datasets", Exchange("datasets"), routing_key="dataset.large"),
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_routes={
        "app.tasks.dataset.process_small_csv": {"queue": "small_datasets"},
        "app.tasks.dataset.process_large_csv": {"queue": "large_datasets"},
    }
)