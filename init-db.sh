#!/bin/sh
set -eu
export APP_DB_CREDENTIAL=$(cat /run/secrets/pg)
psql -v ON_ERROR_STOP=1 -U postgres -d defly_review <<'SQL'
\getenv app_password APP_DB_CREDENTIAL
CREATE ROLE defly NOSUPERUSER NOCREATEDB NOCREATEROLE LOGIN PASSWORD :'app_password';
GRANT CONNECT ON DATABASE defly_review TO defly;
GRANT USAGE, CREATE ON SCHEMA public TO defly;
SQL
unset APP_DB_CREDENTIAL
