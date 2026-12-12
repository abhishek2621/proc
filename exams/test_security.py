from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase, override_settings


class FoundationSecurityTests(TestCase):
    @override_settings(ALLOW_DEMO_SEED=False)
    def test_demo_seed_disabled(self):
        with self.assertRaises(CommandError):
            call_command("seed_demo")
        self.assertFalse(User.objects.exists())

    def test_login_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post("/accounts/login/", {"username": "candidate", "password": "bad"})
        self.assertEqual(response.status_code, 403)

    @override_settings(AXES_FAILURE_LIMIT=2)
    def test_login_limit_on_student_and_admin_entry_points(self):
        for path, username in [("/accounts/login/", "candidate"), ("/admin/login/", "staff")]:
            for _ in range(2):
                response = self.client.post(path, {"username": username, "password": "incorrect"})
            self.assertEqual(response.status_code, 429)
