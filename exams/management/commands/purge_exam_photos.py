from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from exams.models import Attempt


class Command(BaseCommand):
    help = "Count or erase initial exam photos after the approved retention interval."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, required=True, help="Days after the attempt deadline")
        parser.add_argument("--apply", action="store_true", help="Erase the matching photos")

    def handle(self, *args, **options):
        if options["days"] < 1:
            raise CommandError("Specify a retention period of at least one day.")
        cutoff = timezone.now() - timedelta(days=options["days"])
        photos = Attempt.objects.filter(deadline__lt=cutoff).exclude(first_photo=b"")
        if options["apply"]:
            self.stdout.write(f"Photos erased: {photos.update(first_photo=b'')}")
        else:
            self.stdout.write(f"Eligible photos: {photos.count()} (dry run)")
