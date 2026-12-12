from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .models import Exam, PublishedPaper
from .services.publish import publish


class PublicationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        cls.exam = Exam.objects.get()
        cls.student = User.objects.get(username="student1")

    def test_admin_create_assign_publish_and_student_login(self):
        response = self.client.post(reverse("admin:login"), {"username": "faculty", "password": "ExamDemo!2026"})
        self.assertEqual(response.status_code, 302)
        data = {"title": "Python quiz", "duration_minutes": 30, "students": [self.student.pk],
                "questions-TOTAL_FORMS": 3, "questions-INITIAL_FORMS": 0,
                "questions-MIN_NUM_FORMS": 0, "questions-MAX_NUM_FORMS": 1000}
        for i, question in enumerate(self.exam.questions.order_by("pk")):
            for field in ("prompt", "option_a", "option_b", "option_c", "option_d", "key"):
                data[f"questions-{i}-{field}"] = getattr(question, field)
        response = self.client.post(reverse("admin:exams_exam_add"), data)
        self.assertEqual(response.status_code, 302)
        exam = Exam.objects.get(title="Python quiz")
        self.client.post(reverse("admin:exams_exam_changelist"),
                         {"action": "publish_selected", "_selected_action": exam.pk})
        self.client.logout()
        self.client.post(reverse("login"), {"username": "student1", "password": "ExamDemo!2026"})
        url = reverse("preview", args=[exam.publication.pk])
        self.assertContains(self.client.get("/"), url)
        response = self.client.get(url)
        self.assertContains(response, "Time allowed")
        self.assertNotContains(response, 'type="radio"')
        self.assertNotIn("questions", response.context["paper"])
        self.assertNotIn("answer_key", response.context["paper"])

    def test_draft_hidden(self):
        self.client.force_login(self.student)
        self.assertContains(self.client.get("/"), "No published papers assigned.")

    def test_other_student_cannot_open_link(self):
        paper = publish(self.exam.pk)
        self.client.force_login(User.objects.get(username="student2"))
        self.assertNotContains(self.client.get("/"), paper.title)
        self.assertEqual(self.client.get(reverse("preview", args=[paper.pk])).status_code, 404)

    def test_anonymous_redirect(self):
        paper = publish(self.exam.pk)
        self.assertRedirects(self.client.get(f"/papers/{paper.pk}/"),
                             f"/accounts/login/?next=/papers/{paper.pk}/")

    def test_edit_and_repeat_publish_preserve_snapshot(self):
        paper = publish(self.exam.pk)
        first = self.exam.questions.order_by("pk").first()
        first.prompt, first.option_b, first.key = "New prompt", "New choice", "A"
        first.save()
        self.exam.students.clear()
        with self.assertRaises(ValidationError):
            publish(self.exam.pk)
        paper.refresh_from_db()
        self.assertEqual(paper.answer_key, ["B", "C", "A"])
        self.assertEqual(paper.questions[0]["options"][1], "20")
        self.client.force_login(self.student)
        self.assertEqual(paper.questions[0]["prompt"], "What is 25% of 80?")

    def test_invalid_draft_cannot_publish(self):
        self.exam.questions.update(option_a="Same", option_b="same")
        with self.assertRaises(ValidationError):
            publish(self.exam.pk)
        self.assertFalse(PublishedPaper.objects.exists())

    def test_assignment_required(self):
        self.exam.students.clear()
        with self.assertRaises(ValidationError):
            publish(self.exam.pk)
        self.assertFalse(PublishedPaper.objects.exists())
