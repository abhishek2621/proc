# Online Examination System with Webcam Proctoring and Evaluation

Milestone 1 mein faculty Django admin se draft banati hai, MCQs aur students select karti hai, phir paper publish karti hai. Student dashboard published copy kholta hai. Local demo Python 3.13, Django 5.2 aur PostgreSQL 18 par test hua hai.

## Isi laptop par chalayein

Project folder mein Terminal kholein.

```sh
cd "/Users/Zeus/Documents/ChatGPT/proc 2"
source .venv/bin/activate
pg_ctl -D .local/pgdata status || pg_ctl -D .local/pgdata -l .local/postgres.log -o "-c listen_addresses='' -k '$PWD/.local/socket' -p 55432" start
python manage.py runserver 127.0.0.1:8000
```

Browser mein http://127.0.0.1:8000/admin/ kholein. Faculty account `faculty` hai. Students `student1` aur `student2` hain. Local demo mein teeno ka password `ExamDemo!2026` hai.

Exams mein Placement Aptitude draft kholein, teen MCQs aur student1 assignment dekhein, phir Save karein. List mein paper select karein, action Publish selected papers chunein aur Go karein. Apna paper banane ke liye Exams → Add exam use karein.

Private window mein http://127.0.0.1:8000/ kholein aur student1 se login karein. Paper par click karke timing dekhein. Paper URL copy karein. MCQs camera check ke baad timed attempt mein khulte hain. Logout karke student2 se login karein. Dashboard khaali hoga aur preview URL par 404 milega.

Faculty draft mein pehle MCQ ka option aur correct option badal kar Save karein. Draft dobara kholein. Published answer key mein original Q1: B rahega. Student1 ko active attempt mein original option dikhega.

Tests ke liye isi folder mein activated environment se `python manage.py test -v 2` chalayein.

## Fresh checkout par pehli baar

Python 3.13 aur PostgreSQL command-line tools PATH par hone chahiye. Project root mein chalayein. Neeche ka cluster sirf owner ke private local socket par chalega.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
mkdir -m 700 -p .local/socket
initdb -D .local/pgdata -A trust -U exam_local
pg_ctl -D .local/pgdata -l .local/postgres.log -o "-c listen_addresses='' -k '$PWD/.local/socket' -p 55432" start
createdb -h "$PWD/.local/socket" -p 55432 -U exam_local exam_dev
python manage.py migrate
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000
```

Agar apna PostgreSQL use karna hai, PGHOST, PGPORT, PGUSER, PGDATABASE aur EXAM_DB_PASSWORD environment mein set karein. Django tests ke liye role ko test database create karne ki permission chahiye.

## Milestone 2 · Camera check aur timed attempt

Student login ke baad **My papers → paper → Start / resume timed attempt** kholo. **Enable camera** se preview dekho. Permission block ki ho toh browser ki site settings mein Camera ko Allow karo aur **Retry camera** dabao. Webcam preview local hai. **Capture photo and start exam** dabane par server JPEG validate karta hai aur first photo, start time aur deadline ek hi database row mein save karta hai.

Purane published papers ki duration 30 minutes hai. Naye draft mein faculty **Duration minutes** aur optional **Hard close** publish karne se pehle set kar sakti hai. Deadline duration aur hard close mein jo pehle aaye woh hoti hai. Attempt mein option chunne par **Saved** confirmation dekho. Manual **Save answers** bhi available hai. **Submit final answers** se receipt milti hai. Refresh ya resume par saved choices aur original deadline milti hai. Deadline cross hone par server edits reject karta hai.

Is stage mein ek initial photo local PostgreSQL mein store hoti hai. Real-device demo mein apni ya consenting participant ki photo use karein. Automated tests synthetic images use karte hain.

Production architecture, deployment commands, retention aur rehearsal ke liye [college deployment guide](deploy/README.md) padhein.

## Live webcam aur invigilator warnings

Student private window mein assigned paper start kare. Camera check ke baad attempt mein live preview aur viewer ka naam dikhega jab koi monitor connect kare. Faculty doosri window mein apne account se login karke [Live monitoring](http://127.0.0.1:8000/monitor/) khole. **Open monitoring → Watch live video** chune. Faculty video dekhkar apna message type kare aur **Send warning** dabaye. Student ke attempt mein message aur **Acknowledge** button aayega. Acknowledgement faculty ki warning history mein dikh jayega.

Paper owner ke alawa staff ko exam ke **Invigilators** field se assign kar sakte hain. Ek student ko ek waqt mein ek reviewer live dekh sakta hai. Doosre student par switch karne ke liye All attempts link use karein. Camera disconnected ho toh student **Reconnect camera** aur monitor **Watch live video** use kare. Timer chalta rehta hai. Attempt close hone par warning history review ke liye available rehti hai.

WebRTC video browser se authorized viewer tak jata hai. App live recording, microphone capture ya facial recognition nahi karti. Movement ka review aur warning ka decision human invigilator leta hai. Local rehearsal ke liye Chrome ke do profiles/private windows kaafi hain. Alag networks ke liye deploy guide mein TURN setup dekhein.

Optional end-to-end test ke liye test environment mein Playwright aur Google Chrome install karein aur `python manage.py test exams.browser_live` chalayein. Ye isolated test database aur synthetic webcam use karta hai.

Connected live video par faculty **Start voice warning** se apna mic allow karke selected student se bol sakti hai. **Stop speaking** mic release karta hai. Playback block ho toh student **Enable live warning sound** dabaye. Warning history mein event aur acknowledgement store hote hain. Audio recording store nahi hoti.

## Browser gaze review

Gaze tracking is off by default. Set `GAZE_TRACKING_ENABLED=1` and restart the server to enable calibration and gaze alerts.

Student camera check par **Enable camera → Calibrate gaze** chune. Center aur chaar corner dots ko dekhe, head comfortably still rakhe. Exam start se pehle calibration complete hoti hai. Weak measurements ya low light par retry available hai. Successful five-dot calibration aur start photo ke baad hi attempt aur timer shuru hote hain. Live camera, manual warnings aur initial start photo apne existing workflows use karte hain.

Faculty **Live monitoring → Open monitoring** mein **Attempt timeline · review alerts** dekhe. List mein review count hai, attempt detail mein last 50 alerts aur server timestamps hain. Detail page existing 2-second poll use karta hai. Current user aur paper ke calibrated bounds isi tab ke sessionStorage mein rehte hain. Start request mein sirf target count aur do aggregate calibration quality scores jaate hain. Raw samples, raw landmarks aur gaze frames server par send nahi hote. Receipt par bounds aur attempt-scoped pending queue clear hoti hai. Pending reports same UUID ke saath retry hoti hain jab tak attempt active hai.

| Demo setting | Default | Tune at |
| --- | --- | --- |
| Continuous look-away duration | 4,000 ms | Server environment GAZE_THRESHOLD_MS, restart Django and reopen attempt |
| Minimum continuous on-screen return before another alert | 1,000 ms | gaze/estimate.js defaults.rearmMs |
| Sampling / maximum gap | 160 ms (about 6 fps), 650 ms | gaze/estimate.js defaults |
| Input size / inference concurrency | Up to 960 px wide, one frame at a time in a dedicated worker | gaze/sampler.js |
| Calibration | Center + four corners, 500 ms settle, 7 stable samples in a 10 s rolling window, calibration inference age up to 1.8 s, guidance after 12 s on a target; completed dots are retained while waiting | gaze/calibration.js and gaze/estimate.js |
| Quality and range | Stable feature span ≤0.12, axis response ≥0.035 or two consistent edge shifts each ≥0.012 and ≥3× the largest within-target median absolute deviation, eye margin 0.09 eye units, head margin 0.30 rad | gaze/estimate.js |
| Eye quality | Eye opening/width ≥0.12; blink score ≤0.45; bilateral consistency, eye-region brightness and contrast checks | gaze/estimate.js, gaze/worker.js |

Landmarker provides landmarks and pose. The application computes relative iris positions and compares both eyes and head angles with the calibrated envelope. Missing/ambiguous data resets the timer. An unobservable or obscure eye can still produce plausible model points. A student reading from a large screen, moving in their chair, reflections in glasses or a shifted camera can affect this estimate. Invigilators review context. Alerts have no automatic academic consequence.

Setup from the project root: activate the existing virtual environment and run `python manage.py migrate`. Runtime JS, WASM and the model are self-hosted. Production releases also run `python manage.py collectstatic --noinput` and reload the updated Caddyfile (WebAssembly CSP). Reconnections and suspended tabs restart observation timing. Pages without a matching calibration in the current tab report tracking unavailable.

### Implementation map

- config/settings.py and config/urls.py — threshold and POST /attempts/{id}/events.
- exams/models.py, exams/migrations/0006_attemptevent.py, exams/monitoring.py, exams/views.py — typed event, database uniqueness, receipt time, permissions, active-attempt checks, reviewer polling and roster count.
- exams/static/exams/gaze/ — worker, shared-video sampling, estimator, five-target calibration, event queue and receipt cleanup.
- exams/templates/exams/{camera,attempt,receipt,watch,monitor}.html and exams/static/exams/{student-live,timer,watch}.js — device check, exam lifecycle and invigilator views.
- deploy/Caddyfile — same-origin WASM execution for the detector.
- exams/test_gaze.py, exams/browser_gaze.py, tests/gaze.test.mjs — PostgreSQL concurrency/ownership, browser integration and deterministic timing checks.

Run `python manage.py test` and `node --test tests/gaze.test.mjs`. With the existing optional Playwright/Chrome test setup run `python manage.py test exams.browser_gaze exams.browser_live exams.browser_admin`. Browser gaze tests use the actual bundled model for inference smoke and a synthetic webcam for camera failure, keyboard and timer checks. The positive two-session alert rehearsal substitutes deterministic features at the worker boundary. Pilot with consenting students, diverse webcams, lighting, natural question reading, glasses and different screens to measure actual false alerts before selecting a threshold.

### Asset provenance

The vendored browser runtime comes from @mediapipe/tasks-vision 0.10.22-rc.20250304 (Apache-2.0, license included). Runtime filenames are local and source-map references are removed. Package tarball SHA-256: 22394f64b4ad92d1e97a586ea08002d73735a390b726af40beac9bb3b0cc6563. Model: Google's face_landmarker float16 version 1, SHA-256: 64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff. [Google Face Landmarker documentation](https://ai.google.dev/edge/mediapipe/solutions/vision/face_landmarker/web_js) · [Versioned model](https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task).

## Assessment and enrollment

- **Faculty → Admin → Bank questions**: create reusable MCQs with a subject and unit. In a draft exam, select bank questions by searching their subject, unit or prompt. Inline questions and bank questions are snapshotted together on publication. Enable question and option shuffling independently before publishing. An attempt keeps its own order, including after refresh.
- **Superuser → Admin → Import student CSV**: upload UTF-8 CSV with header `roll_number,first_name,last_name,email,department,semester`. Roll numbers become uppercase usernames. Preview shows invalid rows and duplicate rolls. Confirm a valid file to create all accounts atomically and download a private CSV of one-time activation links. Deliver each student only their own link. Use the student-facing HTTPS hostname for production imports.
- **Faculty → Exams → Assign batch**: preview filters by department, semester or roll and add matching students to the draft. Published rosters are fixed.
- **Results dashboard**: staff with exam-edit permission see their own published papers; superusers see all papers. Completed and expired attempts use the marks and wrong-answer penalty published with each question. Unanswered questions earn zero. Faculty can inspect scores and question analysis, including tied wrong options, before releasing a paper or the filtered semester. Release closes the affected papers to new starts and is blocked while they have active attempts. Students can download only their own released marksheets. The superuser can export consolidated released results.
- **Results dashboard → Paper → Extra time approvals**: select an active attempt, enter 1–180 additional minutes and a reason. Approval is recorded with both deadlines, the approving user and the timestamp. An approved extension can exceed the original paper closing time. The student's timer updates on the next successful monitoring poll. The exam supports Tab navigation, a skip-to-question link, native radio-button arrow keys, and previous/next question links.

For a semester demonstration, create a semester session in Admin, enter its course, admission batch, semester and result date, and assign the student roster. Add each subject with its code, credits, faculty and exam window. Publish a draft for each subject. The student timetable shows the exam dates and attempt status. Faculty finalize marks after each paper closes. The student's combined marksheet opens once all subjects are finalized and the scheduled time arrives. A missed paper appears as AB. Students can print the sheet, save it as PDF through the browser, or export CSV.

Campus SSO uses the permanent subject (`sub`) returned by the configured UserInfo endpoint. Before campus sign-in, a superuser links the local user in **Admin → Campus identities** using the exact configured UserInfo URL and the subject supplied by the campus identity administrator. Provision existing SSO users before switching to this version. Local login remains available.
