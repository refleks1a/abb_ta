#!/usr/bin/env bash
# Prepare the Neon database as db/init does for Compose: a login role per service, each owning
# one schema, and pgvector. New passwords are made on every run and go straight to Secret
# Manager, so run deploy.sh afterwards.
. "$(dirname "$0")/common.sh"
need NEON_OWNER_URL
case "$NEON_OWNER_URL" in *-pooler*) echo "Use the direct connection string, without -pooler." >&2; exit 1 ;; esac

g services enable secretmanager.googleapis.com
app_password=$(openssl rand -hex 24)
rag_password=$(openssl rand -hex 24)

# Neither the owner's password nor the new ones appear on a command line, which other processes
# could read: psql takes the first from its environment and the statements from its input.
eval "$(python3 - <<'PY'
import os, shlex
from urllib.parse import parse_qs, unquote, urlsplit
url = urlsplit(os.environ["NEON_OWNER_URL"])
sslmode = parse_qs(url.query).get("sslmode", ["require"])[0]
for name, value in {
    "PGHOST": url.hostname, "PGPORT": str(url.port or 5432), "PGUSER": unquote(url.username),
    "PGPASSWORD": unquote(url.password), "PGDATABASE": url.path.lstrip("/"), "PGSSLMODE": sslmode,
}.items():
    print(f"export {name}={shlex.quote(value)}")
PY
)"
psql -X -q -v ON_ERROR_STOP=1 <<SQL
SET client_min_messages = warning;
CREATE EXTENSION IF NOT EXISTS vector;
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_svc') THEN CREATE ROLE app_svc LOGIN; END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rag_svc') THEN CREATE ROLE rag_svc LOGIN; END IF;
END \$\$;
ALTER ROLE app_svc PASSWORD '$app_password';
ALTER ROLE rag_svc PASSWORD '$rag_password';
ALTER ROLE app_svc SET search_path = app;
ALTER ROLE rag_svc SET search_path = rag, public;
GRANT app_svc, rag_svc TO CURRENT_USER;
CREATE SCHEMA IF NOT EXISTS app AUTHORIZATION app_svc;
CREATE SCHEMA IF NOT EXISTS rag AUTHORIZATION rag_svc;
SQL

# postgresql://owner:password@host/database?options  →  host/database
place=${NEON_OWNER_URL#*@}; place=${place%%\?*}
printf %s "postgresql+asyncpg://app_svc:$app_password@$place?ssl=require" | put_secret abb-app-database-url
printf %s "postgresql+asyncpg://rag_svc:$rag_password@$place?ssl=require" | put_secret abb-rag-database-url
echo "The database is ready. Next: deploy/deploy.sh"
