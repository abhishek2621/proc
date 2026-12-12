from datetime import timedelta

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Attempt, Exam, LiveCall, MonitorWarning
from .services.publish import publish


class MonitoringTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo")
        cls.exam = Exam.objects.get()
        cls.student = User.objects.get(username="student1")
        cls.staff = User.objects.create_user("observer", is_staff=True)
        cls.exam.invigilators.add(cls.staff)
        cls.attempt = Attempt.objects.create(paper=publish(cls.exam.pk), student=cls.student,
            deadline=timezone.now()+timedelta(minutes=15), started_at=timezone.now(), first_photo=b"demo")
        cls.viewer_url = reverse("reviewer-signal", args=[cls.attempt.pk])
        cls.student_url = reverse("student-signal", args=[cls.attempt.pk])

    def setUp(self):
        self.viewer = Client()
        self.viewer.force_login(self.staff)
        self.client.force_login(self.student)

    def offer(self):
        return self.viewer.post(self.viewer_url, {"action": "offer", "sdp": "v=0\r\ndemo"}).json()["generation"]

    def test_signaling_and_revocation(self):
        generation = self.offer()
        state = self.client.post(self.student_url, {"action": "poll", "camera": "ready"}).json()
        self.assertEqual(state["call"]["generation"], generation)
        answer = {"action": "answer", "sdp": "v=0\r\nanswer", "generation": generation}
        self.assertEqual(self.client.post(self.student_url, answer).status_code, 200)
        state = self.viewer.post(self.viewer_url, {"action": "poll", "generation": generation}).json()
        self.assertEqual(state["answer"], answer["sdp"])
        self.assertEqual(state["camera"], "Camera available")
        self.exam.invigilators.clear()
        self.assertIsNone(self.client.post(self.student_url, {"action": "poll"}).json()["call"])
        self.assertEqual(self.viewer.post(self.viewer_url, {"action": "poll"}).status_code, 404)

    def test_warning_acknowledgement_and_closed_history(self):
        row = self.viewer.post(self.viewer_url, {"action": "warn", "message": "Please check framing."}).json()["warnings"][0]
        response = self.client.post(self.student_url, {"action": "ack", "warning": row["id"]})
        self.assertTrue(response.json()["warnings"][0]["acknowledged_at"])
        Attempt.objects.update(submitted_at=timezone.now())
        self.assertEqual(self.client.post(self.student_url, {"action": "poll"}).status_code, 410)
        self.assertEqual(self.viewer.post(self.viewer_url, {"action": "warn", "message": "Late"}).status_code, 410)
        self.assertContains(self.viewer.get(reverse("watch", args=[self.attempt.pk])), "Acknowledged")

    def test_unassigned_users_cannot_watch_or_acknowledge(self):
        self.viewer.force_login(User.objects.create_user("unassigned-staff", is_staff=True))
        self.assertEqual(self.viewer.post(self.viewer_url, {"action": "offer", "sdp": "v=0"}).status_code, 404)
        self.client.force_login(User.objects.get(username="student2"))
        self.assertEqual(self.client.post(self.student_url, {"action": "poll"}).status_code, 404)
        self.assertEqual(self.client.post(self.viewer_url, {"action": "warn", "message": "x"}).status_code, 403)
        self.assertEqual(MonitorWarning.objects.count(), 0)

    def test_expiry_and_stale_signal_cleanup(self):
        generation = self.offer()
        self.assertEqual(self.client.post(self.student_url, {"action": "answer", "generation": "old",
                                                              "sdp": "v=0"}).status_code, 409)
        LiveCall.objects.update(last_seen=timezone.now()-timedelta(seconds=60))
        self.assertIsNone(self.client.post(self.student_url, {"action": "poll"}).json()["call"])
        self.assertEqual(self.viewer.post(self.viewer_url, {"action": "poll", "generation": generation}).status_code, 409)
        call_command("clear_live_calls")
        self.assertFalse(LiveCall.objects.exists())
