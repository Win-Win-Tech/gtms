import pymysql

pymysql.install_as_MySQLdb()

# Expose Celery app so `celery -A patrol_backend worker` discovers tasks.
from .celery import app as celery_app  # noqa: E402

__all__ = ("celery_app",)
