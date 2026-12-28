from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.venues import sync_venues


class Command(BaseCommand):
    help = "Import conference deadlines from the configured sources."

    def handle(self, **options):
        report = sync_venues(timezone.now())
        self.stdout.write(f"{report.created} created, {report.updated} updated")
        if report.errors:
            raise CommandError("\n".join(report.errors))
