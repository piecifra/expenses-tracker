#!/bin/sh
# First-start helper for docker-compose.postgres.yml: create the separate fuel
# database. Runs only while the PostgreSQL data volume is empty.
set -eu

: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${FUEL_DB:?FUEL_DB is required}"

if [ "$FUEL_DB" = "$POSTGRES_DB" ]; then
    echo "FUEL_DB equals POSTGRES_DB; keeping a single database."
    exit 0
fi

echo "Creating fuel database \"$FUEL_DB\" owned by \"$POSTGRES_USER\"."
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --set=fuel_db="$FUEL_DB" --set=owner="$POSTGRES_USER" <<'SQL'
SELECT format('CREATE DATABASE %I OWNER %I', :'fuel_db', :'owner') \gexec
SQL
