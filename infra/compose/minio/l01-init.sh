#!/bin/sh
# Layer 01 object storage: its buckets and the application's own user. Safe to run again.
# The alias "local" (the root user) comes from MC_HOST_local. Nothing here prints a secret.
set -eu

for bucket in ledgerproof-published ledgerproof-proofs ledgerproof-l01-test; do
  mc mb --ignore-existing --with-lock "local/$bucket"
  # Object Lock can only be set when a bucket is made, and "--ignore-existing" says nothing
  # about one that was made without it. This fails for such a bucket.
  if ! mc retention info --default "local/$bucket" >/dev/null; then
    echo "$bucket exists without Object Lock" >&2
    exit 1
  fi
  mc version enable "local/$bucket"
  case "$(mc version info "local/$bucket")" in
    *"versioning is enabled"*) ;;
    *)
      echo "$bucket is not versioned" >&2
      exit 1
      ;;
  esac
done
# In the test bucket a lock lasts a day; the objects themselves stay, as no lifecycle rule
# removes them. The other buckets get their retention with each object.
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
