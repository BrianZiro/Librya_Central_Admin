"""Real multi-process claim test (PostgreSQL required)."""
import multiprocessing as mp
import os

import pytest
from django.db import connections


def _claim_worker(wid, queue, database_config):
    import django
    django.setup()
    from django.conf import settings
    # Django's test runner owns test-database creation. Child worker processes
    # reuse only that database, never the configured base database.
    settings.DATABASES["default"]["NAME"] = database_config["NAME"]
    settings.DATABASES["default"]["USER"] = database_config["USER"]
    settings.DATABASES["default"]["PASSWORD"] = database_config["PASSWORD"]
    settings.DATABASES["default"]["HOST"] = database_config["HOST"]
    settings.DATABASES["default"]["PORT"] = database_config["PORT"]
    from apps.provisioning.models import ProvisioningJob
    from apps.provisioning.worker import claim_next_job
    connections.close_all()
    job = claim_next_job(wid)
    queue.put((wid, job.pk if job else None))
    connections.close_all()


@pytest.mark.django_db(transaction=True)
def test_only_one_worker_wins(school, superuser):
    from apps.provisioning.models import ProvisioningJob

    ProvisioningJob.objects.create(school=school, initiator=superuser)
    database_config = connections["default"].settings_dict.copy()
    assert database_config["NAME"].startswith("test_"), "Worker children must use the isolated test database."
    q = mp.Queue()
    workers = [
        mp.Process(target=_claim_worker, args=(f"w{i}", q, database_config))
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
    from apps.provisioning.models import ProvisioningJob, JobStatus
    from apps.provisioning.worker import claim_next_job
    ProvisioningJob.objects.create(school=school, initiator=superuser)
    job = claim_next_job("worker-A")
    assert job is not None
    job.refresh_from_db()
    assert job.status == JobStatus.CLAIMED
    assert job.worker_id == "worker-A"
