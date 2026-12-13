# The contrib collector is distroless (no shell, no probe binary), so a healthcheck needs
# one: copy a static busybox in from a digest-pinned image (plan R5). Both FROM lines are
# digest-pinned; tools/check_compose.py enforces that.
FROM busybox:1.38.0-musl@sha256:80e38f9a1b39188b8bdb28879178edb322a4402b081a9aedda1924609decd6f6 AS probe

FROM otel/opentelemetry-collector-contrib:0.167.0@sha256:f563e1c93442c64c14b6922c9ec92ef611b74af509987e17014e685d64f2b8d0
COPY --from=probe /bin/busybox /probe/busybox
