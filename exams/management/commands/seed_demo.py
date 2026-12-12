from django.contrib.auth.models import Permission, User
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from exams.models import Exam, Question


class Command(BaseCommand):
    help = "Create local demo accounts and one editable three-question draft."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.ALLOW_DEMO_SEED:
            raise CommandError("Demo accounts are disabled in this environment.")
        for name in ("faculty", "student1", "student2"):
            user, created = User.objects.get_or_create(username=name)
            if created:
                user.set_password("ExamDemo!2026")
                user.is_staff = name == "faculty"
                user.save()
                if user.is_staff:
                    perms = Permission.objects.filter(content_type__app_label="exams",
                        content_type__model__in=["exam", "question"])
                    user.user_permissions.set(perms)
        exam, created = Exam.objects.get_or_create(title="Placement Aptitude",
                                                   owner=User.objects.get(username="faculty"))
        if created:
            exam.students.add(User.objects.get(username="student1"))
            for prompt, choices, key in [
                ("What is 25% of 80?", ["10", "20", "25", "40"], "B"),
                ("Which protocol encrypts web traffic?", ["HTTP", "FTP", "HTTPS", "DNS"], "C"),
                ("Which is a prime number?", ["17", "21", "27", "33"], "A"),
            ]:
                Question.objects.create(exam=exam, prompt=prompt, option_a=choices[0],
                    option_b=choices[1], option_c=choices[2], option_d=choices[3], key=key)
        self.stdout.write("Demo accounts and draft ready.")
