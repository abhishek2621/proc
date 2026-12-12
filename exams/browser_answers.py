"""Answer recovery and timer regression with actual Chrome form controls."""
from pathlib import Path

from django.test import SimpleTestCase


class BrowserAnswerTests(SimpleTestCase):
    def test_empty_draft_restore_and_autosave_after_extension(self):
        from playwright.sync_api import sync_playwright, expect

        scripts = Path(__file__).parent / "static" / "exams"
        markup = """<form id="answers" data-attempt="17"><input name="revision" value="1">
            <input type="checkbox" name="question-1" value="1" checked></form>
            <span id="save-status"></span><span id="extension-status"></span>
            <span id="timer" data-ms="1900" data-deadline="2000"></span>"""
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel="chrome")
            page = browser.new_page()
            page.route("http://exam.test/", lambda route: route.fulfill(body=markup, content_type="text/html")
                       if route.request.method == "GET" else route.abort())
            page.goto("http://exam.test/")
            page.add_script_tag(path=scripts / "answers.js")
            choice = page.get_by_role("checkbox")
            choice.uncheck()
            expect(page.locator("#save-status")).to_contain_text("Save pending")
            page.reload()
            page.add_script_tag(path=scripts / "answers.js")
            expect(choice).not_to_be_checked()
            page.unroute("http://exam.test/")
            page.route("http://exam.test/", lambda route: route.fulfill(json={"revision": 2}))
            page.add_script_tag(path=scripts / "timer.js")
            page.evaluate("window.dispatchEvent(new CustomEvent('exam-deadline', {detail: 62000}))")
            page.wait_for_function("document.querySelector('[name=revision]').value === '2'")
            with page.expect_request(lambda req: req.method == "POST"):
                choice.check()
            expect(page.locator("#save-status")).to_have_text("Saved")
            browser.close()
