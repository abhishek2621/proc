"""Optional browser rehearsal. Run explicitly with Playwright and Chrome installed."""

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.urls import reverse

from .models import Exam
from .services.publish import publish


class LiveVideoBrowserTest(StaticLiveServerTestCase):
    host = "127.0.0.1"

    def test_watch_warn_acknowledge_and_finish(self):
        from playwright.sync_api import sync_playwright

        call_command("seed_demo")
        exam = Exam.objects.get()
        exam.semester = 3
        exam.paper_code = "APT-301"
        exam.save(update_fields=["semester", "paper_code"])
        paper = publish(exam.pk)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel="chrome", headless=True,
                args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                      "--autoplay-policy=no-user-gesture-required"])
            student = browser.new_context(permissions=["camera"]).new_page()
            faculty = browser.new_context(permissions=["microphone"]).new_page()
            # Inspect actual WebRTC receiver statistics in the test browser only.
            student.add_init_script("""window.RTCPeerConnection = class extends RTCPeerConnection {
                constructor(...args) { super(...args); window.testPeer = this; }
            };""")
            try:
                for page, username in [(student, "student1"), (faculty, "faculty")]:
                    page.goto(self.live_server_url + reverse("login"))
                    page.locator("[name=username]").fill(username)
                    page.locator("[name=password]").fill("ExamDemo!2026")
                    page.get_by_role("button", name="Sign in").click()
                student.goto(self.live_server_url + reverse("camera", args=[paper.pk]))
                student.get_by_text("Enable camera", exact=True).click()
                self.assertEqual(student.locator("#calibration").count(), 0)
                student.get_by_text("Capture photo and start exam").click()
                student.wait_for_selector("#answers")
                self.assertEqual(student.locator(".term").inner_text().lower(), "semester 3")
                self.assertIn("APT-301", student.locator(".paper-meta").inner_text())
                student.get_by_role("link",name="Skip to first question").focus()
                student.keyboard.press("Enter")
                self.assertTrue(student.locator("#question-1").evaluate("q => q === document.activeElement"))
                faculty.goto(self.live_server_url + reverse("paper-results", args=[paper.pk]))
                faculty.get_by_label("Additional minutes").fill("10")
                faculty.get_by_role("group", name="student1 · deadline", exact=False).get_by_label("Reason").fill("Approved extra time")
                faculty.get_by_role("button",name="Approve extra time").click()
                student.get_by_text("Extra time approved.",exact=False).wait_for(timeout=10000)
                student.locator("#question-1").get_by_text("Next question").press("Enter")
                self.assertTrue(student.url.endswith("#question-2"))
                flag = student.locator("#question-2 [name=flagged]")
                flag.check()
                student.wait_for_function("document.querySelector('#save-status').textContent === 'Saved'")
                self.assertEqual(student.locator("#answered-count").inner_text(), "0")
                student.locator("#question-1 input").first.check()
                student.wait_for_function("document.querySelector('#save-status').textContent === 'Saved'")
                student.reload()
                student.wait_for_selector("#answers")
                self.assertEqual(student.locator("#answered-count").inner_text(), "1")
                self.assertEqual(student.locator("#unanswered-count").inner_text(), "2")
                self.assertTrue(flag.is_checked())
                self.assertEqual(student.locator(".palette a[href='#question-2']").get_attribute("data-flagged"), "true")
                flag.uncheck()
                student.wait_for_function("document.querySelector('#save-status').textContent === 'Saved'")
                student.reload()
                self.assertFalse(flag.is_checked())
                student.locator(".palette a[href='#question-3']").click()
                for width in (1200, 390):
                    student.set_viewport_size({"width": width, "height": 600})
                    student.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    self.assertGreater(student.evaluate("scrollY"), 0)
                    box = student.locator("#live-video").bounding_box()
                    self.assertGreaterEqual(box["y"], 0)
                    self.assertLessEqual(box["y"] + box["height"], 600)
                    self.assertGreater(box["x"] + box["width"] / 2, width / 2)
                student.set_viewport_size({"width": 1200, "height": 800})
                faculty.goto(self.live_server_url + reverse("monitor"))
                faculty.get_by_text("Open monitoring").click()
                faculty.get_by_text("Watch live video").click()
                faculty.wait_for_function("""() => {
                    const v = document.querySelector('#live-video');
                    return v.videoWidth > 0 && v.getVideoPlaybackQuality().totalVideoFrames >= 5;
                }""", timeout=45000)
                faculty.get_by_text("Start voice warning", exact=True).click()
                student.wait_for_function("""async () => {
                    const audio = document.querySelector('#faculty-audio');
                    const stats = await window.testPeer.getStats();
                    return !audio.paused && [...stats.values()].some(report =>
                        report.type === 'inbound-rtp' && report.kind === 'audio' && report.totalAudioEnergy > 0);
                }""", timeout=15000)
                student.get_by_text("Acknowledge", exact=True).click(timeout=15000)
                faculty.get_by_text("Stop speaking", exact=True).click()
                self.assertTrue(faculty.locator("#silence").is_disabled())
                faculty.locator("#warning-text").fill("Please centre your face.")
                faculty.get_by_text("Send warning", exact=True).click()
                student.get_by_text("Acknowledge", exact=True).click(timeout=15000)
                faculty.wait_for_function("document.querySelector('#warnings').textContent.includes('Acknowledged')")
                student.on("dialog", lambda dialog: dialog.accept())
                student.get_by_text("Submit final answers").click()
                student.get_by_text("Receipt #", exact=False).wait_for()
                faculty.get_by_text("Live monitoring ended.", exact=True).wait_for(timeout=15000)
                self.assertIsNone(faculty.locator("#live-video").evaluate("v => v.srcObject"))
                faculty.goto(self.live_server_url + reverse("paper-results", args=[paper.pk]))
                faculty.get_by_role("button",name="Release results",exact=True).click()
                student.reload()
                student.get_by_role("link",name="View marksheet").click()
                student.get_by_role("heading",name="Student marksheet").wait_for()
            finally:
                browser.close()
