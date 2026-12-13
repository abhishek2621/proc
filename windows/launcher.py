"""Single-user local Windows launcher. Keep this window open during the exam."""
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import queue
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import urlopen
import webbrowser
import zipfile

APP = "OnlineProctoredExam"
HOME_DIR = Path(os.environ["LOCALAPPDATA"]) / APP
RESOURCE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
CLUSTER = HOME_DIR / "database"
SMOKE = "--smoke" in sys.argv


def atomic_json(path, value):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(value, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def initial_credentials():
    return {name: secrets.token_urlsafe(15) for name in ("student1", "student2", "faculty", "demo_admin")}


def configuration():
    path = HOME_DIR / "settings.json"
    if not path.exists():
        if CLUSTER.exists():
            raise RuntimeError("Restore settings.json from the matching backup before starting this database.")
        atomic_json(path, {"secret": secrets.token_urlsafe(48), "database_password": secrets.token_urlsafe(32),
                           "demo_accounts": initial_credentials()})
    return json.loads(path.read_text(encoding="utf-8"))


def free_port(preferred):
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", preferred))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def unpack_database():
    runtime = HOME_DIR / "runtime-pg18.4-1"
    if not runtime.exists():
        with tempfile.TemporaryDirectory(dir=HOME_DIR) as temp:
            stage = Path(temp) / "runtime"
            with zipfile.ZipFile(RESOURCE / "postgres.zip") as archive:
                archive.extractall(stage)
            stage.rename(runtime)
    return runtime / "bin"


def pg(binary, *args, check=True):
    import ctypes
    bin_path = Path(binary).resolve()
    bin_dir = str(bin_path.parent)
    sys_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    parts = [bin_dir, os.path.join(sys_root, "System32"), sys_root]
    env = dict(os.environ)
    for key in list(env):
        if key.upper() == "PATH":
            del env[key]
    env["PATH"] = os.pathsep.join(parts)
    env["SystemRoot"] = sys_root
    env["WINDIR"] = sys_root
    for var in ("_MEIPASS2", "PYTHONHOME", "PYTHONPATH", "LD_LIBRARY_PATH"):
        env.pop(var, None)
    k32 = ctypes.windll.kernel32
    k32.GetDllDirectoryW.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p]
    k32.GetDllDirectoryW.restype = ctypes.c_uint32
    k32.SetDllDirectoryW.argtypes = [ctypes.c_wchar_p]
    k32.SetDllDirectoryW.restype = ctypes.c_int
    old_dir = ctypes.create_unicode_buffer(32768)
    has_old = k32.GetDllDirectoryW(len(old_dir), old_dir) > 0
    k32.SetDllDirectoryW(None)
    try:
        with (HOME_DIR / "launcher-postgres.log").open("ab") as log:
            res = subprocess.run([str(bin_path), *map(str, args)], stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=log, check=False, cwd=bin_dir, env=env,
                                 close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
            if check and res.returncode != 0:
                lines = [
                    f"\n[pg fail] rc={res.returncode} bin={bin_path} exists={bin_path.exists()}",
                    f"cwd={bin_dir} meipass={getattr(sys, '_MEIPASS', None)}",
                    f"PATH={env['PATH']} SystemRoot={sys_root}",
                ]
                if res.returncode == 3221225781:
                    lines.append(f"dll_count={len(list(Path(bin_dir).glob('*.dll')))}")
                    # Probe which DLLs fail to load with altered search path
                    for dll in sorted(Path(bin_dir).glob("*.dll")):
                        if dll.name.lower().startswith("wx"):
                            continue
                        try:
                            k32.LoadLibraryExW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint32]
                            k32.LoadLibraryExW.restype = ctypes.c_void_p
                            h = k32.LoadLibraryExW(str(dll), None, 0x00000008)
                            if not h:
                                err = ctypes.get_last_error()
                                lines.append(f"LOAD_FAIL {dll.name}: winerr={ctypes.FormatError(err) if err else k32.GetLastError()}")
                        except Exception as exc:
                            lines.append(f"LOAD_EXC {dll.name}: {exc}")
                log.write(("\n".join(lines) + "\n").encode("utf-8", "replace"))
                raise subprocess.CalledProcessError(res.returncode, res.args)
            return res.returncode
    finally:
        if has_old:
            k32.SetDllDirectoryW(old_dir.value)


def init_database(bin_dir, config):
    if CLUSTER.exists():
        if (CLUSTER / "PG_VERSION").read_text().strip() != "18":
            raise RuntimeError("This database requires a different PostgreSQL major version.")
        return
    with tempfile.TemporaryDirectory(dir=HOME_DIR) as temp:
        stage = Path(temp) / "new-db"
        password = Path(temp) / "init-password"
        password.write_text(config["database_password"] + "\n", encoding="ascii")
        pg(bin_dir / "initdb.exe", "-D", stage, "-U", "exam_local", "--pwfile", password,
           "--auth=scram-sha-256", "--encoding=UTF8", "--locale=C")
        stage.rename(CLUSTER)


def demo_data(accounts):
    from django.contrib.auth.models import Group, User
    from django.core.management import call_command
    from django.db import transaction
    from exams.models import Exam
    from exams.services.publish import publish

    with transaction.atomic():
        _, first = Group.objects.get_or_create(name="Desktop sample initialized v1")
        if first:
            call_command("seed_demo", stdout=sys.stdout)
            User.objects.create_superuser("demo_admin", password=accounts["demo_admin"])
            for name in ("student1", "student2", "faculty"):
                user = User.objects.get(username=name)
                user.set_password(accounts[name])
                user.save(update_fields=["password"])
            exam = Exam.objects.get(title="Placement Aptitude", owner__username="faculty")
            exam.students.add(User.objects.get(username="student2"))
            publish(exam.pk)


def serve(events, stop):
    ctl = server = http = None
    http_stop = threading.Event()
    owns_database = False
    try:
        config = configuration()
        events.put(("status", "Preparing PostgreSQL…"))
        bin_dir = unpack_database()
        ctl = bin_dir / "pg_ctl.exe"
        init_database(bin_dir, config)
        # The directory lock is held. Recover a server surviving an unclean launcher exit.
        if pg(ctl, "status", "-D", CLUSTER, check=False) == 0:
            pg(ctl, "stop", "-D", CLUSTER, "-m", "fast", "-w")
        db_port = free_port(55432)
        owns_database = True
        pg(ctl, "start", "-D", CLUSTER, "-l", HOME_DIR / "postgres.log", "-w", "-t", "90",
           "-o", f"-h 127.0.0.1 -p {db_port}")
        os.environ.update(DJANGO_SETTINGS_MODULE="config.desktop", EXAM_DESKTOP_SECRET=config["secret"],
                          PGHOST="127.0.0.1", PGPORT=str(db_port), PGUSER="exam_local",
                          PGDATABASE="postgres", EXAM_DB_PASSWORD=config["database_password"])
        import django
        from django.core.management import call_command
        from django.core.wsgi import get_wsgi_application
        from waitress import create_server

        events.put(("status", "Applying migrations and preparing demo accounts…"))
        django.setup()
        call_command("migrate", interactive=False)
        demo_data(config["demo_accounts"])
        application = get_wsgi_application()
        try:
            server = create_server(application, host="127.0.0.1", port=8000)
        except OSError:
            server = create_server(application, host="127.0.0.1", port=0)
        url = f"http://127.0.0.1:{server.effective_port}"
        def pump():
            while not http_stop.is_set():
                server.asyncore.loop(timeout=0.2, count=1, map=server._map)
        http = threading.Thread(target=pump, daemon=True)
        http.start()
        # readiness executes a database query through the running WSGI application.
        with urlopen(url + "/health/ready/", timeout=20) as response:
            if response.status != 200 or response.read().strip() != b"ready":
                raise RuntimeError("Database readiness check failed.")
        if SMOKE:
            atomic_json(HOME_DIR / "smoke-ready.json", {"url": url})
        events.put(("ready", (url, config["demo_accounts"])))
        while not stop.wait(0.3):
            if not http.is_alive():
                raise RuntimeError("The local web server stopped unexpectedly.")
            if SMOKE and (HOME_DIR / "smoke-stop").exists():
                break
    except Exception as exc:
        logging.exception("Application startup or service failure")
        events.put(("error", str(exc)))
    finally:
        try:
            http_stop.set()
            if http:
                http.join(timeout=10)
            if server:
                server.task_dispatcher.shutdown(cancel_pending=False, timeout=30)
                server.asyncore.close_all(server._map)
        finally:
            try:
                if owns_database and pg(ctl, "status", "-D", CLUSTER, check=False) == 0:
                    pg(ctl, "stop", "-D", CLUSTER, "-m", "fast", "-w", "-t", "90")
            except Exception as exc:
                logging.exception("Database shutdown failed")
                events.put(("error", str(exc)))
            events.put(("done", None))


def main():
    import msvcrt
    import tkinter as tk
    from tkinter import messagebox, ttk
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    lock = (HOME_DIR / "instance.lock").open("a+b")
    lock.seek(0)
    root = tk.Tk()
    root.title("Online Proctored Exam")
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        root.withdraw()
        if not SMOKE:
            messagebox.showinfo(root.title(), "The exam launcher is already open.")
        root.destroy()
        return 2
    log = RotatingFileHandler(HOME_DIR / "launcher.log", maxBytes=2000000, backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[log])
    # Windowed PyInstaller processes have no standard output/error streams.
    with (HOME_DIR / "startup.log").open("a", encoding="utf-8", buffering=1) as output:
        sys.stdout = sys.stderr = output
        events, stop = queue.Queue(), threading.Event()
        status = tk.StringVar(value="Starting the local examination system…")
        details = tk.StringVar()
        frame = ttk.Frame(root, padding=20)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, textvariable=status, wraplength=480).pack(anchor="w")
        ttk.Label(frame, textvariable=details, justify="left").pack(anchor="w", pady=8)
        open_button = ttk.Button(frame, text="Open exam portal", state="disabled")
        open_button.pack(anchor="w")
        ttk.Button(frame, text="Third-party notices", command=lambda: os.startfile(RESOURCE / "notices")).pack(anchor="w")
        def close():
            stop.set()
            status.set("Closing services safely…")
            open_button.configure(state="disabled")
        ttk.Button(frame, text="Stop and exit", command=close).pack(anchor="w", pady=6)
        root.protocol("WM_DELETE_WINDOW", close)
        failed = False
        def update():
            nonlocal failed
            while not events.empty():
                kind, value = events.get()
                if kind == "done":
                    root.destroy()
                    return
                if kind == "error":
                    failed = True
                    if not SMOKE:
                        messagebox.showerror(root.title(), f"{value}\nLogs: {HOME_DIR}")
                elif kind == "status":
                    logging.info(value)
                    status.set(value)
                elif kind == "ready" and not stop.is_set():
                    url, accounts = value
                    status.set("Exam portal running. Keep this window open.")
                    details.set(url + "\nInitial demo logins\n" + "\n".join(f"{name}   {pwd}" for name, pwd in accounts.items()))
                    open_button.configure(state="normal", command=lambda u=url: webbrowser.open(u))
                    if not SMOKE:
                        webbrowser.open(url)
            root.after(150, update)
        threading.Thread(target=serve, args=(events, stop), daemon=False).start()
        root.after(100, update)
        root.mainloop()
    lock.close()
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
