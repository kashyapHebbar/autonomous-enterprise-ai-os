#!/usr/bin/env bash
# Run against a disposable PostgreSQL instance, regardless of the deployment environment.
set -euo pipefail
python_bin="${PYTHON:-python3.11}"
export POSTGRES_PASSWORD
POSTGRES_PASSWORD="$("$python_bin" -c 'import secrets; print(secrets.token_hex(24))')"
id="$(docker run -d --rm --tmpfs /var/lib/postgresql/data:rw,size=384m \
  -e POSTGRES_PASSWORD -p 127.0.0.1::5432 postgres:16-alpine)"
cleanup_payment_test_database() {
  docker stop -t 5 "$id" >/dev/null
}
trap cleanup_payment_test_database EXIT
port="$(docker port "$id" 5432/tcp | sed -n 's/^127\.0\.0\.1://p')"
[[ "$port" =~ ^[0-9]+$ ]]
for attempt in $(seq 1 60); do
  if docker exec "$id" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then
    break
  fi
  sleep 1
done
docker exec "$id" pg_isready -h 127.0.0.1 -U postgres
export AEAI_TEST_POSTGRES_URL="postgresql+psycopg://postgres:$POSTGRES_PASSWORD@127.0.0.1:$port/postgres"
unset POSTGRES_PASSWORD
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$python_bin" -m pytest tests/test_payment_architecture.py
