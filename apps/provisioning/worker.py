"""
Durable provisioning worker.

Correctness guarantees:
  1. Atomic claim: SELECT … FOR UPDATE SKIP LOCKED, transitions
     PENDING -> CLAIMED in the same transaction.
  2. Ownership: every DB write that could affect execution filters on
     worker_id. Lost ownership aborts the job locally.
  3. Leases: heartbeat_at renewed by a dedicated thread. Stale jobs
     are recovered by recover_stale_jobs().
  4. Retry accounting: recover_stale_jobs() and manual retry both
     increment retry_count atomically.
  5. Release: transitions to PENDING (retry available) or ATTENTION.
"""

import logging
import os
import signal
import socket
import threading
import time
import uuid

from django.conf import settings
from django.db import close_old_connections, connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.schools.models import School, TenantStatus
from core.services.audit import audit
from .models import (
    IN_FLIGHT_STATES, JobStatus, ProvisioningJob,
)
from .services import execute_job, OwnershipLost

logger = logging.getLogger("apps.provisioning.worker")


def worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


# ---------------------------------------------------------------------------
# Heartbeat
# ---------------------------------------------------------------------------

class Heartbeat(threading.Thread):
    def __init__(self, job_id, wid, interval=None):
        super().__init__(daemon=True, name=f"heartbeat-{job_id}")
        self.job_id = job_id
        self.wid = wid
        self.interval = interval or settings.WORKER_HEARTBEAT_SECONDS
        self._stop_event = threading.Event()

    def run(self):
        while not self._stop_event.wait(self.interval):
            try:
                close_old_connections()
                updated = ProvisioningJob.objects.filter(
                    pk=self.job_id, worker_id=self.wid
                ).update(heartbeat_at=timezone.now())
                if updated == 0:
                    logger.warning(
                        "Heartbeat: job %s no longer owned by %s; stopping",
                        self.job_id, self.wid,
                    )
                    return
            except Exception:
                logger.exception("Heartbeat update failed job=%s", self.job_id)

    def stop(self):
        self._stop_event.set()


# ---------------------------------------------------------------------------
# Stale recovery
# ---------------------------------------------------------------------------

def recover_stale_jobs(stale_after_seconds: int | None = None) -> int:
    stale_after = stale_after_seconds or settings.WORKER_STALE_AFTER_SECONDS
    cutoff = timezone.now() - timezone.timedelta(seconds=stale_after)

    recovered = 0
    with transaction.atomic():
        stale = list(
            ProvisioningJob.objects
            .select_for_update(skip_locked=True)
            .filter(status__in=IN_FLIGHT_STATES)
            .filter(
                Q(heartbeat_at__lt=cutoff)
                | Q(heartbeat_at__isnull=True, claimed_at__lt=cutoff)
                | Q(heartbeat_at__isnull=True, claimed_at__isnull=True,
                    updated_at__lt=cutoff)
            )
        )
        for job in stale:
            old_worker = job.worker_id
            if job.retry_count < job.max_retries:
                job.retry_count += 1
                job.status = JobStatus.PENDING
                job.last_error = (
                    f"Recovered from stale worker {old_worker or '?'} "
                    f"(heartbeat expired after {stale_after}s)."
                )
                job.worker_id = ""
                job.claimed_at = None
                job.heartbeat_at = None
                job.save(update_fields=[
                    "retry_count", "status", "last_error",
                    "worker_id", "claimed_at", "heartbeat_at", "updated_at",
                ])
                logger.warning("Requeued stale job %s (was %s)", job.pk, old_worker)
                audit(admin=None, action="provisioning.recovered",
                      object_type="ProvisioningJob", object_id=str(job.pk),
                      success=True, details={"previous_worker": old_worker})
            else:
                job.status = JobStatus.ATTENTION
                job.last_error = (
                    f"Exceeded max retries after stale worker {old_worker}."
                )
                job.worker_id = ""
                job.claimed_at = None
                job.heartbeat_at = None
                job.save(update_fields=[
                    "status", "last_error",
                    "worker_id", "claimed_at", "heartbeat_at", "updated_at",
                ])
                School.objects.filter(
                    pk=job.school_id, tenant_status=TenantStatus.PROVISIONING,
                ).update(tenant_status=TenantStatus.FAILED, updated_at=timezone.now())
                logger.error("Job %s exceeded retries after stale worker", job.pk)
                audit(admin=None, action="provisioning.attention",
                      object_type="ProvisioningJob", object_id=str(job.pk),
                      success=False,
                      details={"reason": "stale worker, retries exhausted"})
            recovered += 1
    return recovered


# ---------------------------------------------------------------------------
# Claim
# ---------------------------------------------------------------------------

def claim_next_job(wid: str) -> ProvisioningJob | None:
    """
    Atomically claim one PENDING job and move it to CLAIMED.
    Returns the claimed row, or None if no job is available.
    """
    with transaction.atomic():
        candidate = (
            ProvisioningJob.objects
            .select_for_update(skip_locked=True)
            .filter(status=JobStatus.PENDING)
            .order_by("created_at")
            .first()
        )
        return _claim_locked_job(candidate, wid)


def claim_job(job_id: str, wid: str) -> ProvisioningJob | None:
    """Claim a specific pending job for the explicit one-shot command."""
    with transaction.atomic():
        candidate = (
            ProvisioningJob.objects
            .select_for_update(skip_locked=True)
            .filter(pk=job_id, status=JobStatus.PENDING)
            .first()
        )
        return _claim_locked_job(candidate, wid)


def _claim_locked_job(candidate, wid: str) -> ProvisioningJob | None:
    if candidate is None:
        return None
    now = timezone.now()
    updated = ProvisioningJob.objects.filter(
        pk=candidate.pk, status=JobStatus.PENDING,
    ).update(
        status=JobStatus.CLAIMED, worker_id=wid,
        claimed_at=now, heartbeat_at=now, updated_at=now,
    )
    if updated != 1:
        logger.warning("Claim race lost for job %s", candidate.pk)
        return None
    candidate.refresh_from_db()
    logger.info("Worker %s claimed job %s (school=%s)",
                wid, candidate.pk, candidate.school.slug)
    return candidate


# ---------------------------------------------------------------------------
# Release (used on interruption)
# ---------------------------------------------------------------------------

def release_job(job_id: str, wid: str, *, reason: str = "") -> None:
    """Release a claimed job without marking it failed."""
    with transaction.atomic():
        job = (
            ProvisioningJob.objects
            .select_for_update()
            .filter(pk=job_id, worker_id=wid, status__in=IN_FLIGHT_STATES)
            .first()
        )
        if job is None:
            return

        if job.retry_count < job.max_retries:
            job.retry_count += 1
            job.status = JobStatus.PENDING
        else:
            job.status = JobStatus.ATTENTION
        job.last_error = (reason or job.last_error)[:2000]
        job.worker_id = ""
        job.claimed_at = None
        job.heartbeat_at = None
        job.save(update_fields=[
            "retry_count", "status", "last_error",
            "worker_id", "claimed_at", "heartbeat_at", "updated_at",
        ])


# ---------------------------------------------------------------------------
# Run one job
# ---------------------------------------------------------------------------


def run_one_job(job: ProvisioningJob, wid: str) -> None:
    hb = Heartbeat(job.pk, wid)
    hb.start()
    try:
        execute_job(str(job.pk), wid)
    except OwnershipLost:
        logger.warning("Ownership lost for job %s during execution", job.pk)
        # Do not attempt to write further.
    except Exception:
        logger.exception("Job execution crashed: %s", job.pk)
        release_job(str(job.pk), wid, reason="Worker crashed.")
    finally:
        hb.stop()
        hb.join(timeout=10)
        close_old_connections()


# ---------------------------------------------------------------------------
# Loop
# ---------------------------------------------------------------------------

def run_forever():
    wid = worker_id()
    logger.info("Provisioning worker %s starting", wid)

    stop = {"flag": False}

    def _handle_signal(signum, frame):
        logger.info("Worker %s received signal %s; will exit after current job", wid, signum)
        stop["flag"] = True

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    while not stop["flag"]:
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

    logger.info("Worker %s exiting cleanly", wid)
