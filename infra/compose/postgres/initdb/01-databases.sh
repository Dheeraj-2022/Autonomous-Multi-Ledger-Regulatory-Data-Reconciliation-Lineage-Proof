#!/bin/sh
# Runs once, on first initialisation of the postgres-data volume (image initdb hook).
# One login role per consumer, each owning only its own databases (least privilege);
# passwords come from the generated .env via the container environment, never literals.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v lp_pwd="$LEDGERPROOF_DB_PASSWORD" \
  -v tp_pwd="$TEMPORAL_DB_PASSWORD" \
  -v lf_pwd="$LANGFUSE_DB_PASSWORD" <<'SQL'
CREATE ROLE ledgerproof LOGIN PASSWORD :'lp_pwd';
CREATE DATABASE ledgerproof OWNER ledgerproof;

CREATE ROLE temporal LOGIN PASSWORD :'tp_pwd';
CREATE DATABASE temporal OWNER temporal;
CREATE DATABASE temporal_visibility OWNER temporal;

CREATE ROLE langfuse LOGIN PASSWORD :'lf_pwd';
CREATE DATABASE langfuse OWNER langfuse;

\connect ledgerproof
CREATE EXTENSION IF NOT EXISTS vector;
SQL
