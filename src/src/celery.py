"""Celery application configuration for djast.

This module initializes the Celery app instance, loads config from Django
settings (prefixed with ``CELERY_``), and auto-discovers tasks from all
installed Django apps.

Usage in production::

    celery -A src worker --loglevel=info
    celery -A src beat --loglevel=info --scheduler django_celery_beat.schedulers:DatabaseScheduler
"""

from __future__ import annotations

import os

from celery import Celery
from celery.signals import after_setup_logger, beat_init, task_failure, worker_init

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "src.settings")

app = Celery("djast")

app.config_from_object("django.conf:settings", namespace="CELERY")

app.autodiscover_tasks()


# --- AIssue error monitoring (settings: AISSUE_*) ---------------------------------------
# Celery never loads Django middleware, and it replaces the root logger's handlers with its own,
# so the worker and beat start the client and re-add the log handler themselves.
@worker_init.connect
@beat_init.connect
def _init_aissue(**_kwargs) -> None:
    from src.aissue_setup import init_aissue

    init_aissue()


@after_setup_logger.connect
def _add_aissue_log_handler(logger, **_kwargs) -> None:
    from aissue.logging import AIssueHandler

    logger.addHandler(AIssueHandler())


@task_failure.connect
def _report_task_failure(exception=None, **_kwargs) -> None:
    import aissue

    aissue.capture_exception(exception)


@app.task(bind=True, ignore_result=True)
def debug_task(self: Celery) -> None:
    """Diagnostic task — prints the current request for debugging."""
    print(f"Request: {self.request!r}")
