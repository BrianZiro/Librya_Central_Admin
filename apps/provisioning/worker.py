"""
The provisioning worker core.

Implements:
  - Atomic claiming (SELECT ... FOR UPDATE SKIP LOCKED)
  - Leases with heartbeat renewal
  - Stale-job recovery (heartbeat older than WORKER_STALE_AFTER_SECONDS)
  - Max retry enforcement
  - Interrupted-job handling (release claim, leave for retry)
"""

import logging
import os
import socket
import threading
import time
import uuid

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from apps.audit.services import audit
from .models import ProvisioningJob, JobStatus, RETRYABLE_STATES
from .services import execute_job

logger = logging.getLogger("apps.provisioning.worker")


def worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


# ---------------------------------------------------------------------------
# Stale recovery
# ---------------------------------------------------------------------------

def recover_stale_jobs(stale_after_seconds: int | None = None) -> int:
    """
    Finds jobs claimed but with a stale heartbeat and moves them back to
    PENDING (if retries remain) or ATTENTION (if not).

    Returns the number of jobs recovered.
    """
    stale_after = stale_after_seconds or settings.WORKER_STALE_AFTER_SECONDS
    cutoff = timezone.now() - timezone.timedelta(seconds=stale_after)

    in_flight = [
        JobStatus.VALIDATING, JobStatus.DB_CREATION, JobStatus.ENV_SETUP,
        JobStatus.WEBSERVER_CONFIG, JobStatus.MIGRATION,
        JobStatus.ACCOUNT_CREATION, JobStatus.SERVICE_STARTUP,
        JobStatus.HEALTH_CHECK,
    ]

    recovered = 0
    with transaction.atomic():
        qs = (
            ProvisioningJob.objects
            .select_for_update(skip_locked=True)
            .filter(status__in=in_flight, heartbeat_at__lt=cutoff)
        )
        for job in qs:
            old_worker = job.worker_id
            if job.retry_count < job.max_retries:
                job.retry_count += 1
                job.status = JobStatus.PENDING
                job.last_error = (
                    f"Recovered from stale worker {old_worker or '?'} "
                    f"(heartbeat expired)."
                )
                job.worker_id = ""
                job.claimed_at = None
                job.heartbeat_at = None
                job.save(update_fields=[
                    "retry_count", "status", "last_error",
                    "worker_id", "claimed_at", "heartbeat_at", "updated_at",
                ])
                logger.warning(
                    "Recovered stale job %s (was worker=%s); requeued",
                    job.pk, old_worker,
                )
                audit(admin=None, action="provisioning.recovered",
                      object_type="ProvisioningJob", object_id=str(job.pk),
                      success=True,
                      details={"previous_worker": old_worker})
            else:
                job.status = JobStatus.ATTENTION
                job.last_error = (
                    f"Exceeded max retries after worker {old_worker} "
                    f"became stale."
                )
                job.worker_id = ""
                job.claimed_at = None
                job.heartbeat_at = None
                job.save(update_fields=[
                    "status", "last_error",
                    "worker_id", "claimed_at", "heartbeat_at", "updated_at",
                ])
                logger.error(
                    "Job %s exceeded retries after stale worker %s",
                    job.pk, old_worker,
                )
                audit(admin=None, action="provisioning.attention",
                      object_type="ProvisioningJob", object_id=str(job.pk),
                      success=False,
                      details={"reason": "stale worker, max retries exceeded"})
            recovered += 1

    return recovered


# ---------------------------------------------------------------------------
# Claim
# ---------------------------------------------------------------------------

def claim_next_job(wid: str) -> ProvisioningJob | None:
    """
    Atomically claim a single PENDING job.
    Uses SKIP LOCKED so two workers cannot collide.
    """
    with transaction.atomic():
        job = (
            ProvisioningJob.objects
            .select_for_update(skip_locked=True)
            .filter(status=JobStatus.PENDING)
            .order_by("created_at")
            .first()
        )
        if job is None:
            return None

        now = timezone.now()
        job.worker_id = wid
        job.claimed_at = now
        job.heartbeat_at = now
        job.save(update_fields=["worker_id", "claimed_at", "heartbeat_at", "updated_at"])
        logger.info("Worker %s claimed job %s (school=%s)",
                    wid, job.pk, job.school.slug)
        return job


# ---------------------------------------------------------------------------
# Heartbeat thread
# ---------------------------------------------------------------------------

class Heartbeat(threading.Thread):
    """Renew job lease while execution is in progress."""

    def __init__(self, job_id, wid, interval=None):
        super().__init__(daemon=True)
        self.job_id = job_id
        self.wid = wid
        self.interval = interval or settings.WORKER_HEARTBEAT_SECONDS
        self._stop = threading.Event()

    def run(self):
        while not self._stop.wait(self.interval):
            try:
                from django.db import close_old_connections
                close_old_connections()
                ProvisioningJob.objects.filter(pk=self.job_id, worker_id=self.wid).update(
                    heartbeat_at=timezone.now()
                )
            except Exception:
                logger.exception("Heartbeat update failed for job %s", self.job_id)

    def stop(self):
        self._stop.set()


# ---------------------------------------------------------------------------
# One job, guarded
# ---------------------------------------------------------------------------

def run_one_job(job: ProvisioningJob, wid: str) -> None:
    hb = Heartbeat(job.pk, wid)
    hb.start()
    try:
        execute_job(str(job.pk), wid)
    except Exception:
        logger.exception("Job execution crashed: %s", job.pk)
        # Leave status as whatever execute_job set; release the claim
        # so it can be picked up again after stale timeout if applicable.
        try:
            job.release()
        except Exception:
            logger.exception("Could not release job %s", job.pk)
    finally:
        hb.stop()
        # Ensure DB connection is fresh for the next iteration
        close_old_connections()


def close_old_connections():
    from django.db import close_old_connections as _coc
    _coc()


# ---------------------------------------------------------------------------
# Main loop entrypoint used by management command
# ---------------------------------------------------------------------------

def run_forever():
    wid = worker_id()
    logger.info("Provisioning worker %s starting", wid)
    try:
        while True:
            try:
                recover_stale_jobs()
                job = claim_next_job(wid)
                if job is None:
                    time.sleep(settings.WORKER_POLL_INTERVAL)
                    continue
                run_one_job(job, wid)
            except Exception:
                logger.exception("Worker loop iteration failed; sleeping")
                time.sleep(settings.WORKER_POLL_INTERVAL * 2)
    except KeyboardInterrupt:
        logger.info("Worker %s interrupted", wid)