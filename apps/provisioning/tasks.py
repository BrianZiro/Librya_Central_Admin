"""
Job enqueueing is intentionally durable and does not use in-process threads.

A systemd-managed worker claims and executes jobs from the database.
"""


def enqueue_job(job_id):
    # No-op: the database row is the queue. Persistent workers poll it.
    return str(job_id)