"""Settings for the loopback-only Windows distribution."""
import sys

from .settings import *

DEBUG = False
SECRET_KEY = os.environ["EXAM_DESKTOP_SECRET"]
ALLOWED_HOSTS = ["127.0.0.1"]
STATIC_URL = "/static/"
STATIC_ROOT = Path(getattr(sys, "_MEIPASS", BASE_DIR / "build" / "desktop")) / "static"
MIDDLEWARE = [*MIDDLEWARE]
MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")
MEDIA_ROOT = Path(os.environ.get("LOCALAPPDATA", ".")) / "OnlineProctoredExam" / "media"
