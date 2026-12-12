# Online Proctored Exam for Windows x64

## Build and download

1. From the repository root, add the packaging files with `git add .github/workflows/build-windows.yml .gitignore config/desktop.py windows/`. Commit them with `git commit -m "Build standalone Windows exam application"`.
2. Push your commit to your GitHub repository. For the existing main branch use `git push origin main`. If the branch is protected, push a feature branch and merge its pull request. GitHub must have this workflow on the default branch for the manual button to appear.
3. In the repository, open **Actions → Build Windows exam application → Run workflow**. Select the branch containing the packaging files, then click **Run workflow**.
4. Open the completed green run. Under **Artifacts**, download **OnlineProctoredExam-Windows-x64** and extract the ZIP. Distribute its single file, **OnlineProctoredExam.exe**. The ZIP is GitHub's download container.
5. On Windows 10/11 x64, double-click the EXE as the evaluator's normal Windows user. Give first extraction, database creation and migrations time to finish. The launcher opens the default browser when its database-backed health check passes. **Open exam portal** reopens the page.

## Running the demo

The launcher displays four initial login pairs. Passwords are generated separately on first launch and survive restarts. Use **student1** or **student2** to take the published *Placement Aptitude* paper. Use **faculty** to manage papers and monitor assigned attempts. Use **demo_admin** for the Django admin at `/admin/`. Use separate browser profiles for simultaneous roles. If you change a password, the launcher still displays its original first-run value.

Keep the launcher open while working. **Stop and exit**, or closing the launcher window, shuts down the HTTP server and PostgreSQL. Closing the browser tab leaves the services running. Reopening a second EXE shows an already-running notice.

## Architecture and persistence

PyInstaller extracts the Python runtime, Waitress, Django, templates, collected static resources, timezone data, the local MediaPipe/WASM assets, dependency notices and the PostgreSQL payload. The build verifies the pinned SHA-256 of EDB's 18.4-1 Windows x64 binary ZIP. It selects the PostgreSQL binaries, DLLs, lib/share trees and vendor notices, plus the Visual Studio x64 redistributable CRT. PostgreSQL is installed privately for this app and initialized with SCRAM authentication. Both services bind to IPv4 loopback. Waitress prefers port 8000 and otherwise lets Windows allocate a port. PostgreSQL prefers 55432 and selects a free port when occupied.

Data lives in `%LOCALAPPDATA%\OnlineProctoredExam` under the current Windows account. It includes the database, persistent runtime, private instance settings and logs. Keep this directory private. Back up the entire directory after **Stop and exit**. Moving just the EXE to another account or PC starts a new demo. Existing clusters use PostgreSQL major version 18. Preserve a backup and plan a PostgreSQL upgrade before changing major versions.

The macOS development and Gunicorn/Caddy deployment configurations remain available. Desktop packaging uses its own Django settings and Waitress. Database files, real photos, report assets, editor projects and developer virtual environments are excluded from the distribution inputs. See **Third-party notices** in the launcher, the server notices in the persistent runtime directory, and the bundled MediaPipe license at `/static/exams/gaze/vendor/LICENSE.txt`.

## Offline behavior and limits

The portal, password login, exams, grading, TOTP verification, static assets and camera checks run locally. Gaze tracking follows the project's existing opt-in `GAZE_TRACKING_ENABLED=1` setting. Camera access requires a supported browser, device and permission. Local WebRTC monitoring can use direct connections. Campus SSO requires a configured identity provider reachable from the machine. TURN-assisted remote monitoring requires a reachable relay. The desktop distribution is a single-machine demonstration. A college-wide network deployment uses the project's separate deployment configuration.

Building requires internet access for pinned dependencies, GitHub Actions and the PostgreSQL distribution. Running the core demo after downloading the executable works offline. The build does not sign the EXE. University-managed Windows devices may require administrator approval under their software policies.

## Acceptance checks

CI runs the built EXE twice using an isolated user-data path containing spaces, a restricted PATH and a synthetic start photo. It checks initial database setup, migrations, HTTP readiness, student authentication, bundled static/model/WASM responses, the exam form, final submission, alternate HTTP port, duplicate-instance handling, shutdown and persistence of the submitted receipt after restart. Normal launches open the browser automatically. The CI switch suppresses that interactive action.

On a clean **Windows 10 x64** and **Windows 11 x64** machine, check:

- Double-click the single EXE offline from a folder containing spaces, using an account with no Python or PostgreSQL installation. Confirm the launcher opens, the browser appears and the listed logins work.
- Deny camera permission, retry, grant permission and confirm the preview before starting. Test iPhone/external camera selection only when that device is relevant.
- Start the sample paper, save answers, reload, submit and reopen the receipt after a full launcher restart.
- In a second browser profile, sign in as faculty, watch live video, send a warning and check acknowledgement. Test microphone/speaker permissions for voice warnings.
- For a gaze-enabled demonstration, enable the environment flag before launch and complete real calibration on the target webcam.
- Stop the launcher and confirm the application's postgres process exits. Back up the data directory and rehearse restoring it before keeping important records.

If startup fails, inspect `launcher.log`, `launcher-postgres.log`, `startup.log` and `postgres.log` inside the data directory. Preserve the directory when diagnosing startup issues.
