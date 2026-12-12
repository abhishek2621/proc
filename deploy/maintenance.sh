#!/bin/sh
# Run from a daily service or scheduler with the same production environment.
set -eu
cd /srv/exams
: "${PHOTO_RETENTION_DAYS:?Set the approved retention interval}"
export DJANGO_SETTINGS_MODULE=config.production
.venv/bin/python manage.py purge_exam_photos --days "$PHOTO_RETENTION_DAYS" --apply
.venv/bin/python manage.py clearsessions
.venv/bin/python manage.py clear_live_calls
