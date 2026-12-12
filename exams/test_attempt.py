from datetime import timedelta
from io import BytesIO

from PIL import Image
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Attempt, AttemptPhoto, Exam
from .services.publish import publish


CALIBRATION = '{"targets":5,"scores":[2.1,1.5]}'


def photo(kind="JPEG", size=(320, 240)):
    output = BytesIO()
    Image.new("RGB", size, "green").save(output, format=kind)
    return SimpleUploadedFile("photo.jpg", output.getvalue(), content_type="image/jpeg")


class TimedAttemptTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo")
        cls.exam = Exam.objects.get()
        cls.exam.closes_at = timezone.now() + timedelta(minutes=12)
        cls.exam.save()
        cls.paper = publish(cls.exam.pk)
        cls.camera = reverse("camera", args=[cls.paper.pk])
        cls.attempt = reverse("attempt", args=[cls.paper.pk])

    def setUp(self):
        self.client.force_login(User.objects.get(username="student1"))

    @override_settings(GAZE_TRACKING_ENABLED=True)
    def test_preview_and_retry_without_attempt(self):
        self.assertContains(self.client.get(self.camera), "Enable camera")
        self.assertRedirects(self.client.get(self.attempt), self.camera)
        for upload in [None, photo("PNG"), photo(size=(10, 10)), SimpleUploadedFile("broken.jpg", b"broken")]:
            data = {"calibration": CALIBRATION}
            if upload is not None:
                data["photo"] = upload
            self.assertEqual(self.client.post(self.camera, data).status_code, 400)
        for report in [None, "{}", "{", '{"targets":4,"scores":[2,2]}', '{"targets":5,"scores":[1,0]}']:
            data = {"photo": photo()}
            if report is not None:
                data["calibration"] = report
            self.assertEqual(self.client.post(self.camera, data).status_code, 400)
        self.assertFalse(Attempt.objects.exists())

    def test_start_refresh_retry_and_hard_close(self):
        self.assertRedirects(self.client.post(self.camera, {"calibration": CALIBRATION, "photo": photo()}), self.attempt)
        row = Attempt.objects.get()
        self.assertEqual(row.deadline, self.paper.closes_at)
        self.assertEqual(Image.open(BytesIO(row.photo.image)).format, "JPEG")
        self.assertRedirects(self.client.post(self.camera, {"calibration": CALIBRATION, "photo": photo()}), self.attempt)
        self.assertContains(self.client.get(self.attempt), f'data-attempt="{row.pk}"')
        self.assertEqual(Attempt.objects.get().started_at, row.started_at)

    def test_duration_without_close(self):
        self.paper.closes_at = None
        self.paper.save()
        self.client.post(self.camera, {"calibration": CALIBRATION, "photo": photo()})
        row = Attempt.objects.get()
        self.assertEqual(row.deadline - row.started_at, timedelta(minutes=30))

    def test_student_cannot_access_other_paper(self):
        self.client.force_login(User.objects.get(username="student2"))
        self.assertEqual(self.client.post(self.camera, {"calibration": CALIBRATION, "photo": photo()}).status_code, 404)
        self.assertEqual(self.client.get(self.attempt).status_code, 404)
        self.assertFalse(Attempt.objects.exists())

    def test_saved_choice_and_expiry(self):
        self.client.post(self.camera, {"calibration": CALIBRATION, "photo": photo()})
        self.assertRedirects(self.client.post(self.attempt, {"revision": "0", "question-1": "2"}), self.attempt)
        self.assertContains(self.client.get(self.attempt), 'value="2" checked')
        Attempt.objects.update(deadline=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client.post(self.attempt, {"question-1": "1"}).status_code, 409)
        self.assertContains(self.client.get(self.attempt), "Time is up")
        self.assertEqual(Attempt.objects.get().answers, {"1": "2"})

    def test_closed_paper_rejects_start(self):
        self.paper.closes_at = timezone.now() - timedelta(seconds=1)
        self.paper.save()
        self.assertEqual(self.client.post(self.camera, {"calibration": CALIBRATION, "photo": photo()}).status_code, 409)
        self.assertFalse(Attempt.objects.exists())

    def test_opening_time_enforced_on_start(self):
        self.paper.opens_at = timezone.now() + timedelta(minutes=5)
        self.paper.save()
        self.assertContains(self.client.get(reverse("preview", args=[self.paper.pk])), "not opened")
        self.assertEqual(self.client.post(self.camera, {"calibration": CALIBRATION, "photo": photo()}).status_code, 409)
        self.assertFalse(Attempt.objects.exists())

    def test_stale_writer_and_final_receipt(self):
        self.client.post(self.camera, {"calibration": CALIBRATION, "photo": photo()})
        first = {"revision": "0", "question-1": "1"}
        headers = {"accept": "application/json"}
        self.assertEqual(self.client.post(self.attempt, first, headers=headers).json()["revision"], 1)
        self.assertEqual(self.client.post(self.attempt, first, headers=headers).json()["revision"], 1)
        self.assertEqual(self.client.post(self.attempt, {**first, "question-1": "4"}, headers=headers).status_code, 409)
        final = {"revision": "1", "question-1": "2", "action": "submit"}
        self.assertContains(self.client.post(self.attempt, final, follow=True), "Receipt #")
        row = Attempt.objects.get()
        self.assertContains(self.client.post(self.attempt, final), f"Receipt #{row.pk}")
        self.assertEqual(self.client.post(self.attempt, first).status_code, 409)
        self.assertEqual(Attempt.objects.get().answers, {"1": "2"})

    def test_retention_purge_preserves_answer_record(self):
        self.client.post(self.camera, {"calibration": CALIBRATION, "photo": photo()})
        Attempt.objects.update(deadline=timezone.now() - timedelta(days=10), answers={"1": "2"})
        call_command("purge_exam_photos", days=7)
        self.assertTrue(AttemptPhoto.objects.filter(attempt__student=self.exam.students.get()).exists())
        call_command("purge_exam_photos", days=7, apply=True)
        row = Attempt.objects.get()
        self.assertFalse(AttemptPhoto.objects.filter(attempt=row).exists())
        self.assertEqual(row.answers, {"1": "2"})


class AdminRecordTests(TestCase):
    def test_admin_review_and_private_photo(self):
        call_command("seed_demo")
        paper = publish(Exam.objects.get().pk)
        student = User.objects.get(username="student1")
        start_photo = photo().read()
        row = Attempt.objects.create(paper=paper, student=student,
                                     started_at=timezone.now(), deadline=timezone.now()+timedelta(minutes=30),
                                     answers={"1": "2"})
        AttemptPhoto.objects.create(attempt=row, image=start_photo)
        photo_url = reverse("admin:exams_attempt_photo", args=[row.pk])
        detail_url = reverse("admin:exams_attempt_change", args=[row.pk])
        self.client.force_login(User.objects.create_superuser("review-admin"))
        for model in ["attempt", "publishedpaper", "livecall", "monitorwarning", "attemptevent"]:
            self.assertEqual(self.client.get(reverse(f"admin:exams_{model}_changelist")).status_code, 200)
        self.assertContains(self.client.get(detail_url), photo_url)
        self.assertContains(self.client.get(detail_url), "What is 25% of 80?")
        self.assertContains(self.client.get(reverse("admin:exams_publishedpaper_change", args=[paper.pk])), "Open roster")
        self.assertContains(self.client.get(reverse("admin:exams_paper_roster", args=[paper.pk])), "student1")
        response = self.client.get(photo_url)
        self.assertEqual(response.content, start_photo)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.client.post(detail_url, {"answers": "{}"}).status_code, 403)
        for user in [student, User.objects.get(username="faculty")]:
            self.client.force_login(user)
            self.assertIn(self.client.get(photo_url).status_code, (302, 403))
            self.assertIn(self.client.get(detail_url).status_code, (302, 403))
        self.client.force_login(User.objects.get(username="review-admin"))
        AttemptPhoto.objects.filter(attempt=row).delete()
        self.assertContains(self.client.get(detail_url), "No retained photo")
        self.assertEqual(self.client.get(photo_url).status_code, 404)

    def test_large_paper_roster_and_account_directories(self):
        call_command("seed_demo")
        paper = publish(Exam.objects.get().pk)
        students = User.objects.bulk_create([User(username=f"candidate-{n:04}") for n in range(1000)])
        paper.students.add(*students)
        now = timezone.now()
        Attempt.objects.bulk_create([Attempt(paper=paper, student=user, started_at=now,
            deadline=now + timedelta(hours=1), submitted_at=now if n == 0 else None)
            for n, user in enumerate(students)])
        self.client.force_login(User.objects.create_superuser("directory-admin"))
        roster = reverse("admin:exams_paper_roster", args=[paper.pk])
        response = self.client.get(roster)
        self.assertContains(response, "1001 assigned")
        self.assertEqual(len(response.context["page"]), 40)
        self.assertContains(response, "In progress (999)")
        self.assertContains(response, "Submitted (1)")
        self.assertContains(response, "Not started (1)")
        self.assertContains(self.client.get(roster, {"status":"waiting"}), "student1")
        self.assertContains(self.client.get(roster, {"status":"submitted"}), "candidate-0000")
        self.assertEqual(self.client.get(roster, {"q":"candidate-0999"}).context["page"].paginator.count, 1)
        self.assertEqual(len(self.client.get(roster, {"page":26}).context["page"]), 1)
        directory = reverse("admin:auth_user_changelist")
        for role, expected in [("student",1002), ("faculty",1), ("admin",1)]:
            self.assertEqual(self.client.get(directory, {"role":role}).context["cl"].result_count, expected)
        self.client.force_login(User.objects.get(username="faculty"))
        self.assertEqual(self.client.get(roster).status_code, 403)
