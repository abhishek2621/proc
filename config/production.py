"""College deployment. Gunicorn is reachable only by the local TLS proxy."""
import os
import re

from django.core.exceptions import ImproperlyConfigured
from .settings import *  # noqa: F403


def required(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise ImproperlyConfigured(f"Set {name} in the service environment.")
    return value


DEBUG = False
ALLOW_DEMO_SEED = False
SECRET_KEY = required("DJANGO_SECRET_KEY")
if len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5 or SECRET_KEY.startswith("django-insecure-"):
    raise ImproperlyConfigured("Generate a random production signing key.")

domain = required("EXAM_DOMAIN")
if not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*", domain):
    raise ImproperlyConfigured("EXAM_DOMAIN must be one exact DNS hostname.")
ALLOWED_HOSTS = [domain]
CSRF_TRUSTED_ORIGINS = [f"https://{domain}"]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 31536000
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
SESSION_COOKIE_NAME = "__Host-exam-session"
CSRF_COOKIE_NAME = "__Host-exam-csrf"
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SECURE_REFERRER_POLICY = "same-origin"
DATABASES["default"].update({
    "HOST": required("PGHOST"), "NAME": required("PGDATABASE"),
    "PORT": os.environ.get("PGPORT", "5432"), "USER": required("PGUSER"),
    "PASSWORD": required("EXAM_DB_PASSWORD"), "CONN_MAX_AGE": 60, "CONN_HEALTH_CHECKS": True,
})
if not DATABASES["default"]["HOST"].startswith("/"):
    DATABASES["default"]["OPTIONS"] = {"sslmode": "verify-full", "sslrootcert": required("PGSSLROOTCERT")}

MIDDLEWARE = list(MIDDLEWARE)
MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

EXAM_SUPPORT = required("EXAM_SUPPORT")
try:
    PHOTO_RETENTION_DAYS = int(required("PHOTO_RETENTION_DAYS"))
except ValueError as exc:
    raise ImproperlyConfigured("PHOTO_RETENTION_DAYS must be a whole number.") from exc
if PHOTO_RETENTION_DAYS < 1:
    raise ImproperlyConfigured("Choose a positive photo retention period.")

if not TURN_URLS or not TURN_SECRET or any(not u.startswith(("turn:", "turns:")) for u in TURN_URLS):
    raise ImproperlyConfigured("Configure EXAM_TURN_URLS and EXAM_TURN_SECRET for live invigilation.")
