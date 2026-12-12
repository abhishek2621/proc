# College exam deployment

## System ko kaise samjhein

Student laptop → HTTPS → Caddy → loopback Gunicorn → Django → PostgreSQL. Browser camera access secure context mein permission maangta hai. JavaScript countdown display karta hai. Django identity, assignment, opening time, final deadline aur answer revision verify karta hai. PostgreSQL unique constraint duplicate attempt rokta hai. Initial JPEG store hoti hai. Active attempt mein authorized reviewer live video dekh sakta hai. [Browser camera permissions](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)

| Code | Responsibility |
| --- | --- |
| exams/models.py | Draft, frozen paper, candidate assignment aur attempt |
| exams/services/publish.py | Transaction mein publication |
| exams/services/camera.py | Uploaded bytes decode, dimensions check aur JPEG re-encode |
| exams/services/answers.py | Row lock ke andar revision, option validation aur final submission |
| exams/views.py | Authenticated routes, eligibility, time checks aur responses |
| config/production.py | Host, signing key, cookies, database transport aur production static files |
| deploy/Caddyfile, deploy/exam.service | TLS termination aur supervised application process |

Attempt mein har successful save ki revision badhti hai jab answers badalte hain. Duplicate same save safe hai. Dusre tab ke conflicting edit par 409 aata hai. Connection tootne par page pending changes memory mein rakhta hai aur retry karta hai. **Saved** ka matlab server acknowledgement hai. Unsaved choices ke saath tab band karne par woh choices kho sakti hain. Manual final submit ke baad receipt attempt ID se tied hai. Deadline par last committed answers freeze hote hain. Result release alag academic step hai.

## Staging host par install

Reference layout dedicated Linux VM, systemd, Python 3.13, PostgreSQL aur recent Caddy 2 hai. DNS mein exam hostname ko VM se jodein. Public inbound 80/443 Caddy tak rakhein. Gunicorn loopback par rahe. Database private network ya Unix socket par rakhein. Dedicated unprivileged OS account exam, project directory /srv/exams aur naya database banayein. Local demo database aur demo password local practice ke liye hain. Remote PostgreSQL ke liye certificate ka hostname aur CA verify hota hai. PostgreSQL server par app role ko superuser, replication aur database creation privileges se alag rakhein. Runtime DB role ko required table/sequence permissions dein, schema migrations ko release role se chalayen.

Project root se virtual environment banayein.

```sh
cd /srv/exams
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Deployment operator /etc/exams/service.env banaye. File sirf deployment operator aur authorized service ko readable honi chahiye. Shell aur systemd compatible quoted values use karein. Secrets generate karke secret store mein rakhein. Django key ke liye `python3 -c 'import secrets; print(secrets.token_urlsafe(64))'` use kar sakte hain.

```ini
DJANGO_SETTINGS_MODULE=config.production
EXAM_DOMAIN=exam.yourcollege.edu
DJANGO_SECRET_KEY='REPLACE_WITH_GENERATED_SECRET'
EXAM_SUPPORT='Examination Cell · replace with published helpdesk contact'
PHOTO_RETENTION_DAYS=7
EXAM_TURN_URLS="turn:turn.yourcollege.edu:3478?transport=udp turns:turn.yourcollege.edu:5349?transport=tcp"
EXAM_TURN_SECRET=replace-with-relay-shared-secret
PGHOST=db.internal.yourcollege.edu
PGPORT=5432
PGDATABASE=college_exams
PGUSER=exam_runtime
EXAM_DB_PASSWORD='REPLACE_WITH_DATABASE_PASSWORD'
PGSSLROOTCERT=/etc/exams/database-ca.pem
```

7 days sirf configuration example hai. College-approved period set karein aur daily purge job ko isi value se configure karein.

Unix socket deployment mein PGHOST ko socket directory par set karein. Campus DB authentication aur filesystem permissions administrator configure kare. Release shell mein authorized deployment secrets load karein.

```sh
set -a
. /etc/exams/service.env
set +a
.venv/bin/python manage.py check --deploy
.venv/bin/python manage.py migrate
.venv/bin/python manage.py collectstatic --noinput
.venv/bin/python manage.py createsuperuser
```

Migration ke liye upar wali shell mein release role ke PGUSER aur EXAM_DB_PASSWORD use karein. App service ko runtime credentials dein. Production startup missing required secrets ya invalid hostname par fail hota hai. Django deploy check exact exam host par one-year HSTS ke saath W005 aur W021 report karta hai. Subdomain coverage aur browser preload domain owner ke operational decisions hain. [Django deployment checklist](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/)

Service file install karein. Caddyfile mein `{$EXAM_DOMAIN}` ko actual public hostname se replace karein ya Caddy service mein sirf EXAM_DOMAIN environment variable set karein. Caddy ko database credentials ki zarurat nahi hai. Caddy ke persistent certificate storage aur DNS/ports verify karein. [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)

```sh
sudo install -m 644 deploy/exam.service /etc/systemd/system/exam.service
sudo systemctl daemon-reload
sudo systemctl enable --now exam
# Dedicated host: install the reviewed site configuration as /etc/caddy/Caddyfile.
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl enable --now caddy
sudo systemctl reload caddy
curl --fail "https://$EXAM_DOMAIN/health/ready/"
```

## Exam operations

- Admin faculty account ko staff aur exams.Exam / exams.Question ki appropriate add, change aur view permissions de. Faculty apne papers manage karti hai. Students normal active users hain. Faculty aur administrative sign-in ke liye college IdP/MFA ya MFA-protected admin gateway integrate karein. College identity recovery aur roster mapping ki rehearsal karein. [OWASP authentication guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html)
- Opening, duration, hard close aur assignment faculty publish se pehle verify kare. Purane papers ki empty opening time ka matlab immediately available hai. Student notice mein approved evidence retention, authorized reviewer, accommodations aur exam-day support contact publish karein.
- Login protection student aur admin dono endpoints par PostgreSQL-backed hai. Default eight failed attempts par cooldown 15 minutes hai. Helpdesk identity verify karke authorized operator se `manage.py axes_reset_username USERNAME` chala sakta hai. Real cohort mein campus NAT aur rate limits rehearse karein.
- Health probe ke status, HTTP 5xx, save latency, PostgreSQL disk/connections aur backups monitor karein. Rehearsal mein alert ko on-call person tak deliver karake dekhein. Logs mein answers, passwords aur photo bytes record karne se bachein.
- Approved retention interval ke liye `manage.py purge_exam_photos --days N` count deta hai. Review ke baad daily job mein `--apply` add karein. Academic record aur receipt preserved rehte hain. Backups ka apna retention aur deletion schedule rakhein. Sessions ke liye `manage.py clearsessions` schedule karein.
- Encrypted storage aur access-restricted off-host backups configure karein. Recovery target ke hisab se PostgreSQL point-in-time recovery ya dump frequency chunein. Fresh isolated restore DB par pg_restore run karein. Published keys, permissions, attempt counts, saved choices aur receipt IDs compare karein. Recovery time aur last recoverable timestamp record karein. [PostgreSQL backup and restore](https://www.postgresql.org/docs/current/backup-dump.html)

## Real semester exam se pehle sign-off

Staging mein Chrome, Safari aur Edge se keyboard-only navigation, camera denial, consent, login expiry, reconnect, refresh, submit retry aur helpdesk escalation rehearse karein. Ek hi account do devices par abhi sign in kar sakta hai. Revision conflict answers ko overwrite hone se bachata hai. Single answering session aur approved device transfer aage ka implementation hai. Faculty-led scoring, results release, accessibility accommodations aur formal incident resolution workflow bhi pending hain.

Expected concurrency par actual server, proxy aur database use karein. Guide ka target 1,000 candidates hai. Synthetic 50 → 250 → 500 → 1,000 candidates se starts, saves, simultaneous finishes aur worker restart run karein. Save p95, failed requests, DB connections, receipt counts aur acknowledged answers reconcile karein. Two-worker service config initial staging value hai. Capacity sign-off measured results par karein.

Local project tests ke liye `python manage.py test` aur migrations ke liye `python manage.py makemigrations --check --dry-run` chalayein. GitHub workflow push/PR par PostgreSQL tests chalata hai. Release par fresh dependency advisories check karein. Application review, staging TLS, campus backup restore, privacy approval aur expected-load report ko submission ke evidence mein rakhein.

Daily scheduler mein service environment ke saath `/srv/exams/deploy/maintenance.sh` chalayein. Failure alert aur backup expiration separately configure karein. Restore ke baad access enable karne se pehle retention job dobara chalayein.

## Is workspace mein verification

- PostgreSQL suite mein 20 tests pass hue. Concurrent starts par ek attempt bana. Simultaneous conflicting saves mein ek acknowledgement aur ek conflict mila.
- Loopback par temporary certificate ko explicitly trust karke Caddy → Gunicorn → Django → PostgreSQL flow test hua. Login, headers aur database readiness pass hue. Public DNS, public certificate renewal aur campus firewall staging par verify honge.
- Fresh synthetic source database ka custom-format dump alag fresh database mein restore hua. Assigned paper, key, answer, revision aur receipt compare karke match mile.
- Pinned runtime dependencies ke pip-audit scan mein koi known advisory report nahi hui. Deployment date par scan repeat karein.
- GitHub Actions workflow repository mein available hai. Hosted run repository push ke baad verify karein.

## Live invigilation deployment

Production service environment mein **EXAM_TURN_URLS** (space-separated relay URLs) aur **EXAM_TURN_SECRET** required hain. Example URLs `turn:turn.college.edu:3478?transport=udp turns:turn.college.edu:5349?transport=tcp` hain. Apne coturn server par authentication secret configure karein aur usi secret ko app ke secret store se supply karein. Django sirf assigned participants ko exam deadline tak temporary relay credentials deta hai. Public TURN deployment ke liye TLS certificate, UDP/TCP relay port range, rate limits, private destination restrictions aur bandwidth monitoring configure karein. Mobile hotspot aur campus Wi-Fi ke beech pilot karein. [WebRTC TURN guidance](https://webrtc.org/getting-started/turn-server)

Django authenticated HTTPS requests se SDP exchange karata hai. Encrypted video WebRTC par travel karta hai. Student live view mein dekh sakta hai kaun connected hai. App initial JPEG ke alawa video frames persist nahi karti. Monitoring warning ke saath reviewer, message, sent time aur acknowledgement save hote hain. Ended attempt par live API access close hota hai. Signaling lease 25 seconds ki hai. Daily maintenance stale signaling rows clear karti hai. Technical camera status browser-reported hai. Misconduct aur marks decisions ke liye human review chahiye.

Capacity planning mein concurrent viewed feeds, har stream ka bitrate, TURN relay bandwidth aur 2-second signaling polls measure karein. One-monitor-one-feed workflow ko full-cohort video wall se alag size karein. Deployment par actual camera devices, policy notice aur warning record retention approve karein.
