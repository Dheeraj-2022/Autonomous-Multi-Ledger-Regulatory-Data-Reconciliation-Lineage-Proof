# infra/terraform

Cloud module skeletons for production: `network`, `postgres`, `object-store`, `k8s`, `kms`.

**L00 scope: interface only, never applied.** Each module declares typed, described and
validated input variables, and nothing else: no resources, no provider, no backend. The
cloud provider is chosen later in its own ADR, by the deployment layer that owns these
modules. Local development and CI use the compose stack instead (ADR-0004).

| Module | Purpose | Invariants it will serve |
|---|---|---|
| [network](modules/network/README.md) | Private network across ≥ 2 availability zones | tenant isolation at the edge |
| [postgres](modules/postgres/README.md) | Managed PostgreSQL 16, multi-AZ, ≥ 7 days of backups, CMK-encrypted | I-3, I-5 (ledger and audit chain) |
| [object-store](modules/object-store/README.md) | WORM buckets: versioning + object lock, CMK-encrypted | I-5 (raw evidence is immutable) |
| [k8s](modules/k8s/README.md) | Managed Kubernetes for services and Temporal workers | I-4 |
| [kms](modules/kms/README.md) | Data key + asymmetric signing key for the daily audit anchor | I-5, C-3 |

Layout per module: `main.tf` (header naming the owner), `variables.tf`, `outputs.tf`
(planned outputs, as comments), `versions.tf` (`required_version >= 1.9`, which allows
cross-variable validation), `README.md`, and `tests/validation.tftest.hcl`.

## Checking the modules

```bash
uv run python -m tools.terraform validate
```

For every module this runs `terraform fmt -check`, `init -backend=false`, `validate` and
`test` in a digest-pinned `hashicorp/terraform` container, with no network and the module
mounted read-only. The `terraform test` runs plan each module with valid inputs and with
inputs that each validation must reject (`expect_failures`), so a loosened validation fails
the check. CI runs the same command in the `terraform` job.
