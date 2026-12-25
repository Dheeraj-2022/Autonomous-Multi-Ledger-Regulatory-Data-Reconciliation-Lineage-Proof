#!/bin/sh
# Layer 01 object storage: its buckets and the application's own user. Safe to run again.
# The alias "local" (the root user) comes from MC_HOST_local. Nothing here prints a secret.
set -eu

for bucket in ledgerproof-published ledgerproof-proofs ledgerproof-l01-test; do
  mc mb --ignore-existing --with-lock "local/$bucket"
  mc version enable "local/$bucket"
done
# Test objects expire after a day. The other buckets get their retention with each object.
mc retention set --default GOVERNANCE 1d local/ledgerproof-l01-test

mc admin user add local lpi-app "${LPI_S3_SECRET:?}"
# Granted no delete and no governance bypass: see the policy file. MinIO does not fully
# enforce the second (test_ing_objects.py, known gap).
mc admin policy create local lpi-app /l01/lpi-app-policy.json
if ! out=$(mc admin policy attach local lpi-app --user lpi-app 2>&1); then
  case "$out" in
    *"already in effect"*) ;;
    *)
      echo "$out" >&2
      exit 1
      ;;
  esac
fi
