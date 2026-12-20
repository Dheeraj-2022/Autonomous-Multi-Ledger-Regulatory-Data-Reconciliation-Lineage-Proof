#!/bin/sh
# One-shot: create or upgrade Temporal's schemas (replaces the deprecated auto-setup image).
# Idempotent: setup-schema -v 0.0 only initialises versioning, update-schema applies only
# versions newer than the recorded one. Connection settings come from SQL_* env vars.
set -eu

SCHEMA=/etc/temporal/schema/postgresql/v12
for target in "temporal:temporal" "temporal_visibility:visibility"; do
  db="${target%%:*}"
  dir="${target##*:}"
  temporal-sql-tool --db "$db" setup-schema -v 0.0
  temporal-sql-tool --db "$db" update-schema -d "$SCHEMA/$dir/versioned"
done
echo "temporal schemas ready"
