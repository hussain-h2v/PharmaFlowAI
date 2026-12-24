#!/usr/bin/env bash
# Runs each test file in its own database, side by side.
# TEST_OWNER_BASE: connection string without a database name; its role needs CREATEDB and CREATEROLE.
set -uo pipefail
cd "$(dirname "$0")"
base="${TEST_OWNER_BASE:-postgresql://pharmaflow_owner:owner-dev@127.0.0.1}"
pids=()
for file in tests/test_*.py; do
  db="pharmaflow_$(basename "$file" .py)"
  psql -qX "$base/postgres" -c "DROP DATABASE IF EXISTS $db" -c "CREATE DATABASE $db" 2>/dev/null
  # The app role is shared by the whole server, so set it up one database at a time.
  TEST_OWNER_DATABASE_URL="$base/$db" .venv/bin/python -c "import tests.conftest as t; t.cli.migrate()" >/dev/null || exit 1
done
for file in tests/test_*.py; do
  TEST_OWNER_DATABASE_URL="$base/pharmaflow_$(basename "$file" .py)" .venv/bin/python -m pytest -q "$file" "$@" & pids+=($!)
done
status=0
for pid in "${pids[@]}"; do wait "$pid" || status=1; done
exit $status
