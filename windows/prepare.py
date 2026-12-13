"""Prepare only redistributable runtime files. Run from the repository root."""
from hashlib import file_digest
from importlib import metadata
from pathlib import Path
import os
import shutil
import sys
import urllib.request
import zipfile

BUILD = Path("build/desktop")
URL = "https://get.enterprisedb.com/postgresql/postgresql-18.4-1-windows-x64-binaries.zip"
SHA256 = "7effe34c0bf89027b3f171447d351cbc460f4566c8d0f643daec67f140787858"


def pack_database(archive, crt):
    with archive.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != SHA256:
            raise ValueError("PostgreSQL archive checksum mismatch")
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(
        BUILD / "postgres.zip", "w", zipfile.ZIP_DEFLATED
    ) as out:
        for name in source.namelist():
            path = Path(name.removeprefix("pgsql/"))
            if name.endswith("/") or not name.startswith("pgsql/"):
                continue
            if (path.parts[0] in {"lib", "share"} or
                (path.parts[0] == "bin" and (path.suffix.lower() == ".dll" or
                 path.name.lower() in {"pg_ctl.exe", "postgres.exe", "initdb.exe"})) or
                (len(path.parts) == 1 and "license" in path.name.lower())):
                out.writestr(path.as_posix(), source.read(name))
        for dll in crt.iterdir():
            if dll.is_file() and dll.suffix.lower() == ".dll":
                out.write(dll, "bin/" + dll.name)


def notices():
    dest = BUILD / "notices"
    dest.mkdir(exist_ok=True)
    for dist in metadata.distributions():
        for entry in dist.files or ():
            if any(word in entry.name.lower() for word in ("license", "copying", "copyright", "notice")):
                if ".." in entry.parts:
                    continue
                src = Path(dist.locate_file(entry))
                if src.is_file():
                    target = dest / dist.metadata["Name"] / entry
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, target)
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", dest / "Python-LICENSE.txt")


if __name__ == "__main__":
    BUILD.mkdir(parents=True, exist_ok=True)
    archive = BUILD / "postgres-distribution.zip"
    urllib.request.urlretrieve(URL, archive)
    crt = Path(os.environ["EXAM_CRT"])
    if not (crt / "msvcp140.dll").exists():
        raise RuntimeError("Missing Microsoft x64 app-local CRT")
    pack_database(archive, crt)
    notices()
