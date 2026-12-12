import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .auth_security import totp_code
from .models import CampusIdentity, StaffMFA, StudentProfile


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

    def test_staff_mfa_enrollment_enforcement_replay_and_recovery(self):
        student = User.objects.create_user("cand1", password="Password!123")
        staff = User.objects.create_user("invig1", password="Password!123", is_staff=True)
        self.client.force_login(student)
        self.assertEqual(self.client.get(reverse("mfa-setup")).status_code, 403)
        self.assertEqual(self.client.get(reverse("mfa-verify")).status_code, 403)

        self.client.force_login(staff)
        with override_settings(STAFF_MFA_REQUIRED=True):
            self.assertRedirects(self.client.get(reverse("monitor")), reverse("mfa-setup") + "?next=/monitor/", fetch_redirect_response=False)
            self.assertEqual(self.client.get(reverse("monitor"), headers={"accept": "application/json"}).status_code, 403)

        setup = self.client.get(reverse("mfa-setup"))
        secret = setup.context["secret"]
        self.assertContains(setup, "otpauth://totp/")
        self.assertContains(self.client.post(reverse("mfa-setup"), {"code": "000000"}), "Invalid 6-digit code")

        step = int(time.time() // 30)
        enabled = self.client.post(reverse("mfa-setup"), {"code": totp_code(secret, step)})
        self.assertEqual(enabled.status_code, 200)
        self.assertIn("no-store", enabled["Cache-Control"])
        recovery_codes = enabled.context["recovery_codes"]
        self.assertEqual(len(recovery_codes), 8)
        self.assertTrue(StaffMFA.objects.get(user=staff).enabled)

        # Fresh session for enrolled staff requires MFA even when STAFF_MFA_REQUIRED=False.
        fresh = Client()
        fresh.force_login(staff)
        self.assertRedirects(fresh.get(reverse("monitor")), reverse("mfa-verify") + "?next=/monitor/", fetch_redirect_response=False)

        # Replay of the same TOTP step is rejected.
        self.assertContains(fresh.post(reverse("mfa-verify"), {"code": totp_code(secret, step)}), "Invalid authenticator")

        # Valid one-time recovery code succeeds once and cannot be reused.
        ok = fresh.post(reverse("mfa-verify"), {"code": recovery_codes[0], "next": "/monitor/"})
        self.assertRedirects(ok, "/monitor/")
        self.assertEqual(fresh.get(reverse("monitor")).status_code, 200)

        fresh2 = Client()
        fresh2.force_login(staff)
        self.assertContains(fresh2.post(reverse("mfa-verify"), {"code": recovery_codes[0]}), "Invalid authenticator")
        for _ in range(5):
            resp = fresh2.post(reverse("mfa-verify"), {"code": "999999"})
        self.assertEqual(resp.status_code, 429)
        another = Client()
        another.force_login(staff)
        self.assertEqual(another.post(reverse("mfa-verify"), {"code": recovery_codes[1]}).status_code, 429)

    @override_settings(
        SSO_ENABLED=True,
        SSO_PROVIDER_NAME="Campus IdP",
        SSO_CLIENT_ID="exam-app",
        SSO_CLIENT_SECRET="secret",
        SSO_AUTH_URL="https://idp.college.edu/authorize",
        SSO_TOKEN_URL="https://idp.college.edu/token",
        SSO_USERINFO_URL="https://idp.college.edu/userinfo",
    )
    def test_campus_oidc_sso_pkce_state_and_matching(self):
        student = User.objects.create_user("CS2601")
        StudentProfile.objects.create(user=student, roll_number="CS2601", department="CSE", semester=3)
        staff = User.objects.create_user("prof1", email="prof1@college.edu", is_staff=True)
        StaffMFA.objects.create(user=staff, secret="JBSWY3DPEHPK3PXP", enabled=True)

        provider = "https://idp.college.edu/userinfo"
        CampusIdentity.objects.create(user=student, provider=provider, subject="student-id")
        CampusIdentity.objects.create(user=staff, provider=provider, subject="staff-id")

        self.assertContains(self.client.get(reverse("login")), "Sign in with Campus IdP")
        redirect_resp = self.client.get(reverse("sso-login"), {"next": "/"})
        self.assertEqual(redirect_resp.status_code, 302)
        params = parse_qs(urlsplit(redirect_resp.url).query)
        self.assertEqual(params["code_challenge_method"], ["S256"])
        state = params["state"][0]

        # Bad state returns 400.
        self.assertEqual(self.client.get(reverse("sso-callback"), {"code": "abc", "state": "wrong"}).status_code, 400)

        # Restart flow and sign in student by the provisioned subject, despite a conflicting username.
        redirect_resp = self.client.get(reverse("sso-login"))
        state = parse_qs(urlsplit(redirect_resp.url).query)["state"][0]
        with patch("exams.auth_security._exchange_oidc_code", return_value={"access_token": "tok1"}), \
             patch("exams.auth_security._fetch_userinfo", return_value={"sub": "student-id", "username": "prof1"}):
            cb = self.client.get(reverse("sso-callback"), {"code": "auth-code", "state": state})
            self.assertRedirects(cb, "/")
        self.assertEqual(int(self.client.session["_auth_user_id"]), student.pk)

        # Unmatched user gets 403.
        staff_client = Client()
        redirect_resp = staff_client.get(reverse("sso-login"))
        state = parse_qs(urlsplit(redirect_resp.url).query)["state"][0]
        with patch("exams.auth_security._exchange_oidc_code", return_value={"access_token": "tok2"}), \
             patch("exams.auth_security._fetch_userinfo", return_value={"sub": "unknown", "username": "prof1", "email": staff.email, "email_verified": True}):
            self.assertEqual(staff_client.get(reverse("sso-callback"), {"code": "c2", "state": state}).status_code, 403)

        # Staff user matched via provisioned subject still must pass StaffMFA.
        redirect_resp = staff_client.get(reverse("sso-login"), {"next": "/monitor/"})
        state = parse_qs(urlsplit(redirect_resp.url).query)["state"][0]
        with patch("exams.auth_security._exchange_oidc_code", return_value={"access_token": "tok3"}), \
             patch("exams.auth_security._fetch_userinfo", return_value={"sub": "staff-id"}):
            cb = staff_client.get(reverse("sso-callback"), {"code": "c3", "state": state}, follow=False)
            self.assertRedirects(cb, "/monitor/", fetch_redirect_response=False)
        self.assertRedirects(staff_client.get(reverse("monitor")), reverse("mfa-verify") + "?next=/monitor/", fetch_redirect_response=False)
