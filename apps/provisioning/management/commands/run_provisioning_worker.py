"""
Long-running worker. Intended to be started by systemd, NOT by
runserver. Safe to run multiple instances (claims are atomic).
"""

from django.core.management.base import BaseCommand
from apps.provisioning.worker import run_forever


class Command(BaseCommand):
    help = "Run the durable provisioning worker (polls the DB)."

    def handle(self, *args, **options):
        run_forever()