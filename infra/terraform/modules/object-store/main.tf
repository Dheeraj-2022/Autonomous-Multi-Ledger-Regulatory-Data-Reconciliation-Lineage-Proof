# Module: object-store (WORM buckets for raw source blobs and evidence, I-5).
# Owner: the deployment layer (not yet scheduled); the cloud provider is chosen in its own ADR.
# First consumer: L01+ ingestion (raw blobs are content-addressed and never overwritten).
# Local and CI use MinIO with object lock instead (ADR-0004).
# L00 scope: the typed, validated interface only. No resources, no provider, never applied.
