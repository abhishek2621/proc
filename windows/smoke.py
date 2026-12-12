"""Exercise the shipped EXE, using synthetic records and an isolated Windows profile."""
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time

from PIL import Image
import requests

EXE = Path("dist/OnlineProctoredExam.exe").resolve()


def exercise(url, home, restart):
    session = requests.Session()
    session.trust_env = False
    def get(path):
        response = session.get(url + path, timeout=15)
        response.raise_for_status()
        return response
    def post(path, **kwargs):
        response = session.post(url + path, headers={"X-CSRFToken": session.cookies["csrftoken"]},
                                timeout=20, **kwargs)
        response.raise_for_status()
        return response
    for asset in ["admin/css/base.css", "exams/camera.js", "exams/gaze/vendor/face_landmarker.task",
                  "exams/gaze/vendor/wasm/vision_wasm_internal.wasm"]:
        assert len(get("/static/" + asset).content) > 100
    get("/accounts/login/")
    password = json.loads((home / "settings.json").read_text())["demo_accounts"]["student1"]
    dashboard = post("/accounts/login/", data={"username": "student1", "password": password})
    assert "My papers" in dashboard.text and "Placement Aptitude" in dashboard.text
    paper = re.search(r'href="(/papers/\d+/)"', dashboard.text).group(1)
    if not restart:
        assert "Enable camera" in get(paper + "camera/").text
        photo = io.BytesIO()
        Image.new("RGB", (320, 240)).save(photo, "JPEG")
        attempt = post(paper + "camera/", files={"photo": ("sample.jpg", photo.getvalue(), "image/jpeg")})
        assert 'id="answers"' in attempt.text
        receipt = post(paper + "attempt/", data={"question-1": "2", "revision": "0", "action": "submit"})
    else:
        receipt = get(paper + "attempt/")
    assert "Receipt #" in receipt.text and "1 answers recorded" in receipt.text


def main():
    with tempfile.TemporaryDirectory() as temp, socket.socket() as occupied:
        # Occupy the preferred HTTP port if another local process hasn't already.
        try:
            occupied.bind(("127.0.0.1", 8000))
            occupied.listen()
        except OSError:
            pass
        profile = Path(temp) / "Profile With Spaces"
        home = profile / "OnlineProctoredExam"
        env = dict(os.environ, LOCALAPPDATA=str(profile))
        env["PATH"] = os.pathsep.join([os.environ["SystemRoot"], os.environ["SystemRoot"] + r"\System32"])
        for restart in [False, True]:
            ready, stop = home / "smoke-ready.json", home / "smoke-stop"
            ready.unlink(missing_ok=True)
            stop.unlink(missing_ok=True)
            process = subprocess.Popen([EXE, "--smoke"], env=env, cwd=temp)
            try:
                deadline = time.monotonic() + 240
                while not ready.exists():
                    if process.poll() is not None or time.monotonic() > deadline:
                        for log in ["launcher.log", "launcher-postgres.log", "startup.log"]:
                            if (home / log).exists():
                                print((home / log).read_text(errors="replace")[-4000:])
                        raise RuntimeError("Packaged app failed to become ready")
                    time.sleep(0.3)
                url = json.loads(ready.read_text())["url"]
                assert not url.endswith(":8000")
                if not restart:
                    assert subprocess.run([EXE, "--smoke"], env=env, timeout=90).returncode == 2
                exercise(url, home, restart)
            finally:
                if process.poll() is None:
                    stop.touch()
                    process.wait(timeout=120)
            assert process.returncode == 0
            assert not (home / "database/postmaster.pid").exists()
    print("Packaged startup, migrations, login, static assets, attempt, restart and shutdown passed.")


if __name__ == "__main__":
    main()
