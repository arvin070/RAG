from celery import Celery
from celery.signals import setup_logging

from app.core.config import get_settings
from app.core.logging import configure_logging

settings = get_settings()
celery_app = Celery("ragbalance", broker=settings.celery_broker_url.get_secret_value(),
                    backend=settings.celery_result_backend.get_secret_value(),
                    include=["app.workers.documents"])
celery_app.conf.update(
    task_serializer="json", result_serializer="json", accept_content=["json"],
    timezone="UTC", enable_utc=True, broker_connection_retry_on_startup=True,
    task_track_started=True, result_expires=3600, worker_prefetch_multiplier=1,
    task_default_queue="ragbalance",
    beat_schedule={"document-outbox": {"task": "documents.dispatch", "schedule": 30.0}},
    broker_transport_options={"visibility_timeout": 3600},
)


@setup_logging.connect
def setup_worker_logging(**kwargs):
    configure_logging(settings.log_level)
