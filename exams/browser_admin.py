"""Two-tab regression check using real Django login rotation and browser cookies."""
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.urls import reverse

from .models import Exam


class AdminEditSessionTest(StaticLiveServerTestCase):
    def test_save_after_account_switch_and_faculty_relogin(self):
        from playwright.sync_api import sync_playwright

        call_command("seed_demo")
        exam = Exam.objects.get()
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel="chrome")
            context = browser.new_context()
            edit = context.new_page()
            login_tab = context.new_page()

            def login(username):
                login_tab.goto(self.live_server_url + reverse("login"))
                login_tab.locator("[name=username]").fill(username)
                login_tab.locator("[name=password]").fill("ExamDemo!2026")
                login_tab.get_by_role("button", name="Sign in").click()
                login_tab.wait_for_url(self.live_server_url + "/")

            try:
                login("faculty")
                edit.goto(self.live_server_url + reverse("admin:exams_exam_change", args=[exam.pk]))
                edit.locator("#id_title").fill("Edited in original tab")
                login("student1")
                edit.locator("[name=_save]").click()
                edit.locator("#exam-session").wait_for(state="visible")
                self.assertIn("Sign in as faculty", edit.locator("#exam-session").inner_text())
                login("faculty")
                edit.locator("[name=_save]").click()
                edit.wait_for_url(self.live_server_url + reverse("admin:exams_exam_changelist"))
            finally:
                browser.close()
        self.assertEqual(Exam.objects.get().title, "Edited in original tab")
