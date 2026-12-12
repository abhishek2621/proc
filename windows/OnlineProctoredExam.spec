# Executed by PyInstaller on Windows x64.
from pathlib import Path
from PyInstaller.utils.hooks import (collect_data_files, collect_submodules,
                                    collect_delvewheel_libs_directory, copy_metadata)
import os

root = Path(SPECPATH).parent
stage = root / "build/desktop"
os.environ["DJANGO_SETTINGS_MODULE"] = "config.desktop"
os.environ["EXAM_DESKTOP_SECRET"] = "collect-only"
datas = [(str(stage / "postgres.zip"), ".")]
datas += [(str(stage / item), item) for item in ["static", "notices"]]
datas += [(str(root / "exams/templates"), "exams/templates")]
datas += collect_data_files("tzdata")
for package in ["django", "axes", "exams"]:
    datas += collect_data_files(package, include_py_files=True,
                                includes=["**/migrations/*.py", "**/management/commands/*.py"])
dll_data, dll_binaries = collect_delvewheel_libs_directory("psycopg_binary")
datas += dll_data
datas += copy_metadata("django-axes") + copy_metadata("psycopg-binary")
hidden = ["config.urls", "config.desktop", "django.db.backends.postgresql.base",
          "whitenoise.middleware", "psycopg_binary.pq", "psycopg_binary._psycopg"]
for package in ["exams", "axes", "django.contrib", "django.core.management.commands", "encodings"]:
    hidden += collect_submodules(package, filter=lambda n: not any(
        part.startswith(("test", "browser_")) for part in n.split(".")))
a = Analysis([str(root / "windows/launcher.py")], pathex=[str(root)], datas=datas, binaries=dll_binaries,
             hiddenimports=hidden, excludes=["gunicorn", "playwright", "pytest"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="OnlineProctoredExam",
          console=False, upx=False)
