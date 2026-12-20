#!/usr/bin/env bash
# Runs once, as the Postgres superuser, when the Compose volume is first created.
#
# Each service gets its own login role that owns exactly one schema. The application API
# cannot read RAG tables and vice versa: they exchange data over HTTP/JSON, not SQL.
# pgvector needs superuser to install, so it is created here rather than in a migration.
# The same layout is created in "<db>_test" so integration tests never touch dev data.
set -euo pipefail

psql_su() { psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" "$@"; }

psql_su --dbname "$POSTGRES_DB" \
  -v app_password="$APP_DB_PASSWORD" \
  -v rag_password="$RAG_DB_PASSWORD" <<'SQL'
CREATE ROLE app_svc LOGIN PASSWORD :'app_password';
CREATE ROLE rag_svc LOGIN PASSWORD :'rag_password';
ALTER ROLE app_svc SET search_path = app;
ALTER ROLE rag_svc SET search_path = rag, public;
SQL

psql_su --dbname "$POSTGRES_DB" -c "CREATE DATABASE \"${POSTGRES_DB}_test\""

for database in "$POSTGRES_DB" "${POSTGRES_DB}_test"; do
  psql_su --dbname "$database" <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA app AUTHORIZATION app_svc;
CREATE SCHEMA rag AUTHORIZATION rag_svc;
SQL
done
