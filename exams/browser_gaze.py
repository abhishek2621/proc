"""Chrome rehearsal with real worker smoke and deterministic synthetic gaze observations."""
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from .models import Exam
from .services.publish import publish


@override_settings(GAZE_TRACKING_ENABLED=True)
class BrowserGazeTests(StaticLiveServerTestCase):
    host = "127.0.0.1"

    def test_gaze_review(self):
        from playwright.sync_api import sync_playwright

        call_command("seed_demo")
        paper = publish(Exam.objects.get().pk)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel="chrome", args=["--use-fake-device-for-media-stream",
                "--use-fake-ui-for-media-stream", "--enable-unsafe-swiftshader"])
            student = browser.new_context(permissions=["camera"]).new_page()
            viewer = browser.new_context().new_page()
            try:
                for page, user in [(student, "student1"), (viewer, "faculty")]:
                    page.goto(self.live_server_url + reverse("login"))
                    page.locator("[name=username]").fill(user)
                    page.locator("[name=password]").fill("ExamDemo!2026")
                    page.get_by_role("button", name="Sign in").click()
                url = self.live_server_url + reverse("camera", args=[paper.pk])
                student.goto(url)
                # Exercise actual bundled JS, WASM, task model and VIDEO inference on a blank frame.
                smoke = student.evaluate("""async () => {
                    const w = new Worker('/static/exams/gaze/worker.js');
                    try {
                        return await new Promise((resolve,reject) => {
                            setTimeout(()=>reject(Error('worker initialization timed out')),25000);
                            w.onerror = e => reject(Error(e.message));
                            w.onmessage = async ({data}) => {
                                if(data.error) reject(Error(data.error));
                                else if(data.stage) return;
                                else if(data.ready) {
                                    const canvas = new OffscreenCanvas(320,240);
                                    canvas.getContext("2d").fillRect(0,0,320,240);
                                    const frame = canvas.transferToImageBitmap();
                                    w.postMessage({frame,time:performance.now()},[frame]);
                                } else resolve(data.sample);
                            };
                            w.postMessage({init:true,fallback:true});
                        });
                    } finally { w.terminate(); }
                }""")
                self.assertIsNone(smoke)
                # Substitute only the worker output; use actual camera lifecycle, samples,
                # calibration, timer, queue, CSRF, DB and invigilator polling.
                student.add_init_script("""const nativeTimeout = window.setTimeout;
                    window.setTimeout = (fn,ms,...args) => nativeTimeout(fn, ms === 20000 ? 100 : ms, ...args);
                    const NativeWorker = Worker;
                    window.Worker = class {
                        constructor(url, ...args) {
                            if (!String(url).includes('/gaze/worker')) return new NativeWorker(url,...args);
                            this.closed = false;
                        }
                        terminate(){this.closed=true; sessionStorage.setItem("test-worker-terminated","yes");}
                        postMessage(data) {
                            if(data.init && !data.fallback && !sessionStorage.testedHungWorker) {
                                sessionStorage.testedHungWorker = "yes";
                                if (document.querySelector("#gaze-dot").hidden) throw Error("Hidden first dot");
                                return;
                            }
                            if(data.frame) data.frame.close();
                            const dot = document.querySelector('#gaze-target[open] #gaze-dot');
                            const feature = dot && window.testPauseAtDot === dot.style.left ? null : dot ? [parseFloat(dot.style.left)/4000+.44,
                                parseFloat(dot.style.top)/4000+.44,0,0] :
                                window.testSample === undefined ? [.45,.45,0,0] : window.testSample;
                            setTimeout(()=>{if(!this.closed)this.onmessage({data:data.init?{ready:true}:
                                {sample:feature,points:[]}})}, data.frame && dot?.style.left === "50%" ? 850 : 1);
                        }
                    };""")
                student.reload()
                student.get_by_text("Enable camera", exact=True).click()
                self.assertTrue(student.locator("#start").is_disabled())
                student.evaluate('window.testPauseAtDot = "7%"')
                student.get_by_text("Calibrate gaze", exact=True).click()
                student.get_by_text("Look at the dot · 1 of 5", exact=True).wait_for()
                self.assertTrue(student.locator("#gaze-dot").is_visible())
                student.get_by_text("Keep looking at dot 2 of 5.", exact=False).wait_for(timeout=25000)
                student.evaluate("window.testPauseAtDot = null")
                student.get_by_text("Calibration ready.", exact=False).wait_for(timeout=20000)
                self.assertTrue(student.locator("#calibrate").is_hidden())
                student.get_by_text("Capture photo and start exam").click()
                student.get_by_text("Gaze estimate: on screen").wait_for()
                self.assertTrue(student.locator("#calibrate").is_hidden())
                # Resume in a tab without saved calibration, then recover on the active exam.
                student.evaluate("sessionStorage.removeItem(document.querySelector('#gaze-state').dataset.key)")
                student.reload()
                student.get_by_text("No usable calibration in this tab.", exact=False).wait_for()
                student.get_by_text("Calibrate gaze", exact=True).click()
                student.get_by_text("Gaze estimate: on screen").wait_for(timeout=20000)
                viewer.goto(self.live_server_url + reverse("monitor"))
                viewer.get_by_text("Open monitoring").click()
                student.evaluate("window.testSample=[1,.45,0,0]")
                student.wait_for_timeout(1200)
                student.evaluate("window.testSample=null")
                student.get_by_text("Gaze estimate: tracking unclear").wait_for()
                self.assertEqual(viewer.locator("#review-events li").filter(has_text="Possible look-away").count(),0)
                events = []
                def retry(route):
                    events.append(route.request.post_data_json)
                    response = route.fetch()
                    if len(events) == 1:
                        route.abort()  # server committed; browser lost the response
                    else:
                        route.fulfill(response=response)
                student.route("**/attempts/*/events", retry)
                student.evaluate("window.testSample=[1,.45,0,0]")
                student.locator("#question-1 input[type=radio]").first.check()
                student.get_by_text("Saved",exact=True).wait_for()
                viewer.get_by_text("Possible look-away · 4 sec",exact=False).wait_for(timeout=15000)
                student.wait_for_timeout(4500)
                self.assertEqual(len(events),2)
                self.assertEqual(events[0], events[1])
                self.assertEqual(viewer.locator("#review-events li").count(),1)
                student.evaluate('sessionStorage.removeItem("test-worker-terminated")')
                student.on("dialog",lambda d:d.accept())
                student.get_by_text("Submit final answers").click()
                student.get_by_text("Receipt #",exact=False).wait_for()
                self.assertIsNone(student.evaluate("sessionStorage.getItem(document.querySelector('#gaze-cleanup').dataset.key)"))
                self.assertEqual(student.evaluate('sessionStorage.getItem("test-worker-terminated")'), "yes")
                viewer.reload()
                viewer.get_by_text("Possible look-away · 4 sec",exact=False).wait_for()
            finally:
                browser.close()

    def test_real_worker_fallback_and_keyboard_save(self):
        from playwright.sync_api import sync_playwright

        call_command("seed_demo")
        paper = publish(Exam.objects.get().pk)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel="chrome", args=["--use-fake-device-for-media-stream",
                "--use-fake-ui-for-media-stream", "--enable-unsafe-swiftshader"])
            page = browser.new_context(permissions=["camera"]).new_page()
            try:
                page.goto(self.live_server_url + reverse("login"))
                page.locator("[name=username]").fill("student1")
                page.locator("[name=password]").fill("ExamDemo!2026")
                page.get_by_role("button", name="Sign in").click()
                page.goto(self.live_server_url + reverse("camera", args=[paper.pk]))
                page.get_by_text("Enable camera", exact=True).click()
                page.get_by_text("Calibrate gaze", exact=True).click()
                page.get_by_text("Keep looking at dot 1 of 5.", exact=False).wait_for(timeout=25000)
                page.get_by_text("Cancel calibration", exact=True).click()
                self.assertTrue(page.get_by_role("button", name="Retry calibration").is_visible())
                self.assertTrue(page.locator("#start").is_disabled())
                # The blank camera cannot calibrate. Seed a completed calibration result
                # to exercise the real worker separately on the active exam page.
                page.evaluate("""() => {
                    const bounds = [[.3,.7],[.3,.7],[-.2,.2],[-.2,.2]];
                    sessionStorage.setItem(document.querySelector('#calibration').dataset.key,JSON.stringify(bounds));
                    dispatchEvent(new CustomEvent("gaze-calibrated",{detail:{bounds,report:{targets:5,scores:[2,2]}}}));
                }""")
                page.get_by_text("Capture photo and start exam").click()
                page.get_by_text("Gaze estimate: tracking unclear").wait_for()
                initial = page.locator("#timer").inner_text()
                option = page.locator("#question-1 input[type=radio]").first
                option.focus()
                page.keyboard.press("Space")
                page.get_by_text("Saved", exact=True).wait_for(timeout=3000)
                page.wait_for_function("initial => document.querySelector('#timer').textContent !== initial",
                                       arg=initial, timeout=3000)
                self.assertTrue(option.is_checked())
                # The exam contains MCQs. An isolated input probes keystrokes while inference runs.
                page.evaluate("""() => { const field=document.createElement('input');
                    field.id='typing-probe'; document.body.append(field); field.focus(); }""")
                page.keyboard.type("semester exam", delay=40)
                self.assertEqual(page.locator("#typing-probe").input_value(), "semester exam")
            finally:
                browser.close()
