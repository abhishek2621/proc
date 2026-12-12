from datetime import timedelta

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Attempt, AttemptEvent, AttemptPresence, DeviceTransfer, Exam, LiveCall, MonitorWarning, PaperAnnouncement
from .monitoring import HEARTBEAT_WRITE_INTERVAL, LEASE
from .services.publish import publish
from .test_attempt import photo


class MonitoringTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo")
        cls.exam = Exam.objects.get()
        cls.student = User.objects.get(username="student1")
        cls.staff = User.objects.create_user("observer", is_staff=True)
        cls.exam.invigilators.add(cls.staff)
        cls.attempt = Attempt.objects.create(paper=publish(cls.exam.pk), student=cls.student,
            deadline=timezone.now()+timedelta(minutes=15), started_at=timezone.now())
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

    def test_presence_heartbeat_throttling_and_monitor_labels(self):
        monitor_url = reverse("monitor")
        self.assertContains(self.viewer.get(monitor_url), "Waiting for student")

        self.client.post(self.student_url, {"action": "poll", "camera": "ready"})
        presence = AttemptPresence.objects.get(attempt=self.attempt)
        first_seen = presence.camera_seen_at
        self.assertEqual(presence.camera_status, "ready")
        self.assertContains(self.viewer.get(monitor_url), "Camera available")

        # Repeated poll within HEARTBEAT_WRITE_INTERVAL avoids redundant DB writes.
        self.client.post(self.student_url, {"action": "poll", "camera": "ready"})
        presence.refresh_from_db()
        self.assertEqual(presence.camera_seen_at, first_seen)

        # Status changes write immediately.
        self.client.post(self.student_url, {"action": "poll", "camera": "off"})
        presence.refresh_from_db()
        self.assertEqual(presence.camera_status, "off")
        self.assertGreaterEqual(presence.camera_seen_at, first_seen)
        self.assertContains(self.viewer.get(monitor_url), "Camera unavailable")

        # Aging past HEARTBEAT_WRITE_INTERVAL refreshes camera_seen_at.
        stale_heartbeat = timezone.now() - HEARTBEAT_WRITE_INTERVAL - timedelta(seconds=1)
        AttemptPresence.objects.filter(pk=presence.pk).update(camera_seen_at=stale_heartbeat)
        self.client.post(self.student_url, {"action": "poll", "camera": "off"})
        presence.refresh_from_db()
        self.assertGreater(presence.camera_seen_at, stale_heartbeat)

        # Aging past LEASE marks connection interrupted.
        AttemptPresence.objects.filter(pk=presence.pk).update(camera_seen_at=timezone.now() - LEASE - timedelta(seconds=1))
        self.assertContains(self.viewer.get(monitor_url), "Connection interrupted")

    def test_live_call_throttling_conflict_and_stop(self):
        other = User.objects.create_user("observer2", is_staff=True)
        self.exam.invigilators.add(other)
        other_client = Client()
        other_client.force_login(other)

        generation = self.offer()
        call = LiveCall.objects.get(attempt=self.attempt)
        initial_seen = call.last_seen

        # Another invigilator cannot steal an active call.
        self.assertEqual(other_client.post(self.viewer_url, {"action": "offer", "sdp": "v=0\r\nother"}).status_code, 409)

        # Reviewer poll within HEARTBEAT_WRITE_INTERVAL skips last_seen write.
        self.viewer.post(self.viewer_url, {"action": "poll", "generation": generation})
        call.refresh_from_db()
        self.assertEqual(call.last_seen, initial_seen)

        # Reviewer poll after HEARTBEAT_WRITE_INTERVAL updates last_seen.
        aged = timezone.now() - HEARTBEAT_WRITE_INTERVAL - timedelta(seconds=1)
        LiveCall.objects.filter(pk=call.pk).update(last_seen=aged)
        self.viewer.post(self.viewer_url, {"action": "poll", "generation": generation})
        call.refresh_from_db()
        self.assertGreater(call.last_seen, aged)

        # Stopping frees the call for another invigilator.
        self.assertEqual(self.viewer.post(self.viewer_url, {"action": "stop", "generation": generation}).status_code, 200)
        self.assertFalse(LiveCall.objects.exists())
        self.assertEqual(other_client.post(self.viewer_url, {"action": "offer", "sdp": "v=0\r\nother"}).status_code, 200)

    def test_single_device_lock_and_approved_transfer(self):
        from uuid import uuid4

        paper = self.attempt.paper
        self.attempt.delete()
        camera_url = reverse("camera", args=[paper.pk])
        attempt_url = reverse("attempt", args=[paper.pk])

        device1 = Client()
        device1.force_login(self.student)
        self.assertRedirects(device1.post(camera_url, {"photo": photo()}), attempt_url)
        attempt = Attempt.objects.get()
        self.assertTrue(attempt.session_token)
        self.assertEqual(device1.post(attempt_url, {"revision": "0", "question-1": "1"},
                                      headers={"accept": "application/json"}).status_code, 200)

        device2 = Client()
        device2.force_login(self.student)
        blocked_html = device2.get(attempt_url)
        self.assertEqual(blocked_html.status_code, 409)
        self.assertContains(blocked_html, "Attempt active on another device", status_code=409)
        blocked_json = device2.post(attempt_url, {"revision": "1", "question-1": "2"},
                                    headers={"accept": "application/json"})
        self.assertEqual(blocked_json.status_code, 409)
        self.assertTrue(blocked_json.json()["locked"])
        blocked_live = device2.post(reverse("student-signal", args=[attempt.pk]), {"action": "poll"})
        self.assertEqual(blocked_live.status_code, 409)
        self.assertTrue(blocked_live.json()["locked"])
        blocked_event = device2.post(reverse("attempt-events", args=[attempt.pk]),
                                     {"event_type": "TAB_SWITCH", "duration_ms": 1500, "client_event_id": str(uuid4())},
                                     content_type="application/json")
        self.assertEqual(blocked_event.status_code, 409)

        viewer_url = reverse("reviewer-signal", args=[attempt.pk])
        self.assertEqual(self.viewer.post(viewer_url, {"action": "transfer", "reason": "  "}).status_code, 400)
        res = self.viewer.post(viewer_url, {"action": "transfer", "reason": "Laptop froze"})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()["device_locked"])
        self.assertEqual(DeviceTransfer.objects.filter(attempt=attempt, approved_by=self.staff).count(), 1)
        attempt.refresh_from_db()
        self.assertEqual(attempt.session_token, "")

        # New device binds cleanly; old device is now locked out while attempt is active.
        self.assertEqual(device2.get(attempt_url).status_code, 200)
        self.assertEqual(device2.post(attempt_url, {"revision": "1", "question-1": "2"},
                                      headers={"accept": "application/json"}).status_code, 200)
        self.assertEqual(device1.get(attempt_url).status_code, 409)
        self.assertEqual(device1.post(reverse("student-signal", args=[attempt.pk]), {"action": "poll"}).status_code, 409)

        # Submitting closes the attempt and allows viewing the receipt.
        self.assertContains(device2.post(attempt_url, {"revision": "2", "action": "submit"}, follow=True), "Receipt #")
        self.assertContains(device1.get(attempt_url), f"Receipt #{attempt.pk}")

        admin_client = Client()
        admin_client.force_login(User.objects.create_superuser("transfer-admin"))
        self.assertEqual(admin_client.get(reverse("admin:exams_devicetransfer_changelist")).status_code, 200)

    def test_batch_broadcast_announcement_delivery_and_permissions(self):
        paper = self.attempt.paper
        announce_url = reverse("monitor-announce")

        # Students and unassigned staff cannot broadcast to this paper.
        self.assertEqual(self.client.post(announce_url, {"paper": paper.pk, "message": "Nope"}).status_code, 403)
        other_staff = Client()
        other_staff.force_login(User.objects.create_user("other-staff", is_staff=True))
        self.assertEqual(other_staff.post(announce_url, {"paper": paper.pk, "message": "Nope"}).status_code, 404)

        # Assigned invigilator can broadcast; empty messages are rejected.
        self.assertRedirects(self.viewer.post(announce_url, {"paper": paper.pk, "message": "   "}), reverse("monitor"))
        self.assertEqual(PaperAnnouncement.objects.count(), 0)
        self.assertRedirects(
            self.viewer.post(announce_url, {"paper": paper.pk, "message": "Ignore option D typo in Q2."}),
            reverse("monitor"),
        )
        self.assertEqual(PaperAnnouncement.objects.count(), 1)
        self.assertContains(self.viewer.get(reverse("monitor")), "Ignore option D typo in Q2.")

        # Student sees announcement both in polling payload and initial attempt render.
        state = self.client.post(self.student_url, {"action": "poll", "camera": "ready"}).json()
        self.assertEqual(state["announcements"][0]["message"], "Ignore option D typo in Q2.")
        self.assertContains(self.client.get(reverse("attempt", args=[paper.pk])), "Ignore option D typo in Q2.")

        admin_client = Client()
        admin_client.force_login(User.objects.create_superuser("announce-admin"))
        self.assertEqual(admin_client.get(reverse("admin:exams_paperannouncement_changelist")).status_code, 200)

    def test_monitor_alert_priority_filters_and_json_refresh(self):
        from uuid import uuid4

        student2 = User.objects.get(username="student2")
        paper = self.attempt.paper
        paper.students.add(student2)
        clean_attempt = Attempt.objects.create(
            paper=paper, student=student2, started_at=timezone.now() + timedelta(seconds=5),
            deadline=timezone.now() + timedelta(minutes=15),
        )
        AttemptPresence.objects.create(attempt=self.attempt, camera_status="ready", camera_seen_at=timezone.now())
        AttemptPresence.objects.create(attempt=clean_attempt, camera_status="ready", camera_seen_at=timezone.now())

        # self.attempt gets an unacknowledged warning and a review event; it should outrank newer clean_attempt.
        MonitorWarning.objects.create(attempt=self.attempt, reviewer=self.staff, message="Check screen")
        AttemptEvent.objects.create(
            attempt=self.attempt, event_type=AttemptEvent.Type.TAB_SWITCH,
            duration_ms=1500, client_event_id=uuid4(),
        )

        monitor_url = reverse("monitor")
        data = self.viewer.get(monitor_url, headers={"accept": "application/json"}).json()
        self.assertEqual(data["active_count"], 2)
        self.assertEqual(data["attention_count"], 1)
        self.assertEqual([r["student"] for r in data["rows"]], ["student1", "student2"])
        self.assertTrue(data["rows"][0]["attention"])
        self.assertFalse(data["rows"][1]["attention"])
        self.assertEqual(data["rows"][0]["unacked_count"], 1)
        self.assertEqual(data["rows"][0]["review_count"], 1)
        self.assertEqual(data["rows"][0]["latest_label"], "Tab or window left")

        # Needs attention view returns only flagged/issue attempts.
        attention = self.viewer.get(monitor_url, {"view": "attention"}, headers={"accept": "application/json"}).json()
        self.assertEqual([r["student"] for r in attention["rows"]], ["student1"])

        # Recent sort orders chronologically (clean_attempt was started later).
        recent = self.viewer.get(monitor_url, {"sort": "recent"}, headers={"accept": "application/json"}).json()
        self.assertEqual([r["student"] for r in recent["rows"]], ["student2", "student1"])

        # Submitted attempts leave active/attention counts and sort below active rows.
        Attempt.objects.filter(pk=self.attempt.pk).update(submitted_at=timezone.now())
        after_submit = self.viewer.get(monitor_url, headers={"accept": "application/json"}).json()
        self.assertEqual(after_submit["active_count"], 1)
        self.assertEqual(after_submit["attention_count"], 0)
        self.assertEqual([r["student"] for r in after_submit["rows"]], ["student2", "student1"])
        active_only = self.viewer.get(monitor_url, {"view": "active"}, headers={"accept": "application/json"}).json()
        self.assertEqual([r["student"] for r in active_only["rows"]], ["student2"])
