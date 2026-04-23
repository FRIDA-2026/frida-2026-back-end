from celery import Celery
from kombu import Queue, Exchange

celery_app = Celery(
    "dataset_processor",
    broker="amqp://guest:guest@rabbitmq:5672//",
    backend="redis://redis:6379/0",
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