#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if [[ ! -x .venv/bin/python || ! -f .local/pgdata/PG_VERSION ]]; then
    echo 'Local setup missing. Complete "Fresh Checkout Setup" in README.md first.' >&2
    exit 1
fi
if ! command -v pg_ctl >/dev/null; then
    echo 'pg_ctl is missing from PATH. Add your PostgreSQL bin directory and retry.' >&2
    exit 1
fi

export DJANGO_SETTINGS_MODULE=config.settings
export PGHOST="$PWD/.local/socket" PGPORT=55432 PGDATABASE=exam_dev PGUSER=exam_local
mkdir -p "$PGHOST"
if ! pg_ctl -D .local/pgdata status >/dev/null; then
    # pg_ctl passes server options through a shell. Quote paths containing spaces.
    socket_arg=$(.venv/bin/python -c 'import os, shlex; print(shlex.quote(os.environ["PGHOST"]))')
    pg_ctl -D .local/pgdata -l .local/postgres.log -w \
        -o "-c listen_addresses='' -k $socket_arg -p 55432" start
fi

.venv/bin/python manage.py migrate --noinput
exec .venv/bin/python manage.py runserver "127.0.0.1:${EXAM_PORT:-8000}"
