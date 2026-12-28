import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from mail.outbox import tick


class Command(BaseCommand):
    help = "Send the emails that are due now."

    def add_arguments(self, parser):
        parser.add_argument("--every", type=int, metavar="SECONDS", help="Keep running, once per interval.")

    def handle(self, *, every, **options):
        while True:
            self.stdout.write(str(tick(timezone.now())))
            self.stdout.flush()
            if not every:
                return
            time.sleep(every)
            close_old_connections()
