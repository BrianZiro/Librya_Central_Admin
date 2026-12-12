"""Real multi-process claim test (PostgreSQL required)."""
import multiprocessing as mp
import os
import time

import pytest
from django.db import connections
from django.utils import timezone

from apps.provisioning.models import ProvisioningJob, JobStatus
from apps.provisioning.worker import claim_next_job


def _claim_worker(wid, queue, dsn):
    os.environ["DATABASE_URL"] = dsn
    from django.conf import settings
    import django
    django.setup()
    connections.close_all()
    job = claim_next_job(wid)
    queue.put((wid, job.pk if job else None))
    connections.close_all()


@pytest.mark.django_db(transaction=True)
def test_only_one_worker_wins(school, superuser):
    ProvisioningJob.objects.create(school=school, initiator=superuser)
    q = mp.Queue()
    workers = [
        mp.Process(target=_claim_worker, args=(f"w{i}", q, "postgres"))
        for i in range(4)
    ]
    for w in workers:
        w.start()
    for w in workers:
        w.join(timeout=10)

    claims = [q.get(timeout=2) for _ in workers]
    winners = [c for c in claims if c[1] is not None]
    assert len(winners) == 1, f"Expected exactly one winner, got {winners}"


@pytest.mark.django_db
def test_claim_transitions_to_claimed(school, superuser):
    ProvisioningJob.objects.create(school=school, initiator=superuser)
    job = claim_next_job("worker-A")
    assert job is not None
    job.refresh_from_db()
    assert job.status == JobStatus.CLAIMED
    assert job.worker_id == "worker-A"