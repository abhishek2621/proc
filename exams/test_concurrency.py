from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connections
from django.test import Client, TransactionTestCase
from django.urls import reverse

from .models import Attempt, Exam
from .services.publish import publish
from .test_attempt import CALIBRATION, photo


class ConcurrentAttemptTests(TransactionTestCase):
    def test_simultaneous_starts_and_writes(self):
        call_command("seed_demo")
        paper = publish(Exam.objects.get().pk)
        student = User.objects.get(username="student1")
        clients = [Client(), Client()]
        for client in clients:
            client.force_login(student)
        barrier = Barrier(2, timeout=10)

        def post(client, url, form):
            try:
                barrier.wait()
                return client.post(url, form, headers={"accept": "application/json"}).status_code
            finally:
                connections.close_all()

        camera = reverse("camera", args=[paper.pk])
        attempt = reverse("attempt", args=[paper.pk])
        with ThreadPoolExecutor(max_workers=2) as workers:
            starts = [workers.submit(post, client, camera, {"calibration": CALIBRATION, "photo": photo()}) for client in clients]
            self.assertEqual([f.result() for f in starts], [302, 302])
            self.assertEqual(Attempt.objects.count(), 1)
            edits = [workers.submit(post, client, attempt, {"revision": "0", "question-1": str(i)})
                     for i, client in enumerate(clients, 1)]
            self.assertEqual(sorted(f.result() for f in edits), [200, 409])
        self.assertEqual(Attempt.objects.get().revision, 1)
