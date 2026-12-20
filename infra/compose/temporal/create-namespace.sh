#!/bin/sh
# One-shot: ensure the `default` namespace exists. TEMPORAL_ADDRESS is set by compose.
#
# Bounded retry: right after the server reports healthy its frontend can still time out
# gRPC calls (observed in L00 Task 6: the first attempt failed with "context deadline
# exceeded" 3 s after start, an identical re-run succeeded). Success is only ever
# confirmed by `describe`, so a create that raced with an earlier one is harmless.
set -u

attempts=60
i=1
while :; do
  if temporal operator namespace describe --namespace default --command-timeout 5s \
    >/dev/null 2>&1; then
    echo "namespace default is registered (attempt $i)"
    exit 0
  fi
  last_error=$(temporal operator namespace create --namespace default --retention 72h \
    --command-timeout 5s 2>&1) || true
  if [ "$i" -ge "$attempts" ]; then
    echo "namespace default not registered after $attempts attempts: $last_error" >&2
    exit 1
  fi
  i=$((i + 1))
  sleep 2
done
