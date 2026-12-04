#!/bin/sh
# Runs once on first container start (docker-entrypoint-initdb.d).
# Creates the least-privilege application role. The app role is NOT a superuser and does NOT have BYPASSRLS,
# so PostgreSQL row-level security policies apply to every query the API makes.
set -e
APP_USER="${APP_DB_USER:-dukaaniq_app}"
APP_PASS="${APP_DB_PASSWORD:-dukaaniq_app_dev}"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-SQL
  DO \$\$
  BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${APP_USER}') THEN
      CREATE ROLE ${APP_USER} LOGIN PASSWORD '${APP_PASS}' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
  END
  \$\$;
  GRANT CONNECT ON DATABASE ${POSTGRES_DB} TO ${APP_USER};
SQL
# Test databases only on development machines (set CREATE_TEST_DATABASES=false on local business servers / cloud).
if [ "${CREATE_TEST_DATABASES:-true}" = "true" ]; then
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-SQL
  SELECT 'CREATE DATABASE dukaaniq_test OWNER ${POSTGRES_USER}' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'dukaaniq_test')\gexec
  SELECT 'CREATE DATABASE dukaaniq_test_cloud OWNER ${POSTGRES_USER}' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'dukaaniq_test_cloud')\gexec
  GRANT CONNECT ON DATABASE dukaaniq_test TO ${APP_USER};
  GRANT CONNECT ON DATABASE dukaaniq_test_cloud TO ${APP_USER};
SQL
fi
