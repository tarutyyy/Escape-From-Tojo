#!/bin/sh
set -eu
cd /opt/tojo/db
case "$POSTGRES_DB" in tojo_dev|tojo_test|tojo_prod) ;; *) exit 2;; esac
{
cat <<'SQL'
BEGIN;
SELECT pg_advisory_xact_lock(170001);
CREATE TABLE IF NOT EXISTS public.schema_migrations (
    filename text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now()
);
\getenv writer_password TOJO_COLLECTOR_PASSWORD
SELECT NOT EXISTS (SELECT FROM pg_roles WHERE rolname='tojo_collector') AS new_writer \gset
\if :new_writer
CREATE ROLE tojo_collector LOGIN PASSWORD :'writer_password';
\endif
SQL
for path in migrations/[0-9]*.sql; do
  printf "SELECT NOT EXISTS (SELECT FROM public.schema_migrations WHERE filename='%s') AS needed \\gset\n" "$path"
  echo '\if :needed'
  cat "$path"
  echo "INSERT INTO public.schema_migrations(filename) VALUES ('$path');"
  echo '\endif'
done
cat <<'SQL'
\getenv reader_password TOJO_READER_PASSWORD
SELECT NOT EXISTS (SELECT FROM pg_roles WHERE rolname='tojo_reader') AS missing \gset
\if :missing
CREATE ROLE tojo_reader LOGIN PASSWORD :'reader_password';
\endif
GRANT USAGE ON SCHEMA dashboard TO tojo_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA dashboard TO tojo_reader;
GRANT USAGE ON SCHEMA monitor TO tojo_collector;
GRANT SELECT, INSERT, UPDATE ON monitor.attempt TO tojo_collector;
-- Only synthetic data in dev and test.
SELECT current_database() <> 'tojo_prod' AS synthetic \gset
\if :synthetic
GRANT USAGE ON SCHEMA observation TO tojo_collector;
GRANT INSERT ON observation.summary TO tojo_collector;
\endif
COMMIT;
SQL
} | psql -X -q -v ON_ERROR_STOP=1 -U postgres -d "$POSTGRES_DB"
