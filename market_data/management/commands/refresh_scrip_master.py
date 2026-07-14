"""Download the latest Angel One instrument master.

Run daily (Windows Task Scheduler / cron) so option & future tokens stay current:
    python manage.py refresh_scrip_master
"""

from django.core.management.base import BaseCommand

from market_data import scrip_master


class Command(BaseCommand):
    help = "Download/refresh Angel One's instrument (scrip) master."

    def handle(self, *args, **options):
        try:
            count = scrip_master.refresh(force=True)
        except scrip_master.ScripMasterError as exc:
            self.stderr.write(self.style.ERROR(f"Refresh failed: {exc}"))
            return
        self.stdout.write(self.style.SUCCESS(f"Instrument master refreshed — {count:,} instruments."))
