from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from exams.models import LiveCall
from exams.monitoring import LEASE


class Command(BaseCommand):
    help = "Discard signaling data from expired webcam connections."

    def handle(self, **options):
        now = timezone.now()
        rows = LiveCall.objects.filter(Q(last_seen__lte=now-LEASE) | Q(attempt__deadline__lte=now)
                                       | Q(attempt__submitted_at__isnull=False))
        count, _ = rows.delete()
        self.stdout.write(f"Expired video connections cleared: {count}")
