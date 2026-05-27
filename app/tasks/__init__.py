from celery import Celery
from celery.schedules import crontab
from app.core.config import settings

celery_app = Celery(
    "office_fastapi",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["app.tasks.jobs"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    beat_schedule={
        "auto-mark-absent-daily": {
            "task":     "app.tasks.jobs.auto_mark_absent",
            "schedule": crontab(hour=23, minute=0),
        },
    },
)
