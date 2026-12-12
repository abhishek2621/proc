from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connections
from django.test import Client, TransactionTestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Attempt, Exam
from .services.publish import publish


@override_settings(GAZE_TRACKING_ENABLED=True)
class GazeEventTests(TransactionTestCase):
    def setUp(self):
        call_command("seed_demo")
        self.student = User.objects.get(username="student1")
        self.attempt = Attempt.objects.create(paper=publish(Exam.objects.get().pk), student=self.student,
            started_at=timezone.now(), deadline=timezone.now()+timedelta(minutes=10))
        self.url = reverse("attempt-events", args=[self.attempt.pk])
        self.payload = {"event_type": "POSSIBLE_LOOK_AWAY", "client_event_id": str(uuid4()), "duration_ms": 4100}
        self.client.force_login(self.student)

    def post(self, **changes):
        return self.client.post(self.url, {**self.payload, **changes}, content_type="application/json")

    def test_duplicate_and_validation(self):
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(self.post().status_code, 200)
        self.assertEqual(self.post(duration_ms=5000).status_code, 409)
        for invalid in [{"duration_ms": 3999}, {"duration_ms": True}, {"client_event_id": "bad"},
                        {"event_type": "CHEATING"}, {"landmarks": []}]:
            self.assertEqual(self.post(**invalid).status_code, 400)
        self.assertEqual(self.attempt.events.count(), 1)

    def test_concurrent_retries(self):
        clients = [Client(), Client()]
        for client in clients:
            client.force_login(self.student)
        barrier = Barrier(2, timeout=10)

        def send(client):
            try:
                barrier.wait()
                return client.post(self.url, self.payload, content_type="application/json").status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(send, clients)), [200, 201])
        self.assertEqual(self.attempt.events.count(), 1)

    def test_owner_csrf_and_closed_attempt(self):
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.student)
        self.assertEqual(csrf.post(self.url, self.payload, content_type="application/json").status_code, 403)
        self.client.force_login(User.objects.get(username="student2"))
        self.assertEqual(self.post().status_code, 404)
        self.client.force_login(self.student)
        Attempt.objects.update(submitted_at=timezone.now())
        self.assertEqual(self.post().status_code, 410)
        Attempt.objects.update(submitted_at=None, deadline=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.post().status_code, 410)
        self.assertFalse(self.attempt.events.exists())

    def test_expanded_proctoring_events_and_gaze_toggle(self):
        with override_settings(GAZE_TRACKING_ENABLED=False):
            self.assertEqual(self.post().status_code, 410)
            self.assertEqual(self.post(event_type="MULTIPLE_FACES", duration_ms=2000).status_code, 410)
            self.assertEqual(self.post(event_type="TAB_SWITCH", duration_ms=1200,
                                       client_event_id=str(uuid4())).status_code, 201)
            self.assertEqual(self.post(event_type="FULLSCREEN_EXIT", duration_ms=1000,
                                       client_event_id=str(uuid4())).status_code, 201)
            self.assertEqual(self.post(event_type="WINDOW_BLUR", duration_ms=1000,
                                       client_event_id=str(uuid4())).status_code, 201)
            self.assertEqual(self.post(event_type="CLIPBOARD_ACTION", duration_ms=1000,
                                       client_event_id=str(uuid4())).status_code, 201)

        self.assertEqual(self.post(event_type="MULTIPLE_FACES", duration_ms=999,
                                   client_event_id=str(uuid4())).status_code, 400)
        self.assertEqual(self.post(event_type="MULTIPLE_FACES", duration_ms=2100,
                                   client_event_id=str(uuid4())).status_code, 201)
        self.assertEqual(self.post(event_type="NO_FACE", duration_ms=3100,
                                   client_event_id=str(uuid4())).status_code, 201)

        viewer = Client()
        viewer.force_login(User.objects.get(username="faculty"))
        watch_page = viewer.get(reverse("watch", args=[self.attempt.pk]))
        self.assertContains(watch_page, "Multiple faces detected")
        self.assertContains(watch_page, "No face detected")
        self.assertContains(watch_page, "Tab or window left")
        self.assertContains(watch_page, "Fullscreen exited")
        self.assertContains(watch_page, "Window focus lost")
        self.assertContains(watch_page, "Copy or paste attempted")
