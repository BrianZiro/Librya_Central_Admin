"""
Lightweight in-process enqueue with a thread pool.

For a full production deployment, replace this with systemd-managed
worker processes or Celery/RQ. This file intentionally stays small so
that the rest of the codebase is agnostic.
"""
import logging
import threading
from .services import run_provisioning_job

logger = logging.getLogger("apps.provisioning")


def enqueue_job(job_id):
    def _run():
        try:
            run_provisioning_job(job_id)
        except Exception:
            logger.exception("Unhandled worker error for job=%s", job_id)

    t = threading.Thread(target=_run, daemon=True)
    t.start()