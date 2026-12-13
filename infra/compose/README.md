# infra/compose

Local stack: Postgres 16 + pgvector, Temporal + UI, MinIO, Langfuse v3 (+ ClickHouse, Redis), OTel Collector. All images digest-pinned, all long-running services health-checked. Use `make pull` then `make up`.
