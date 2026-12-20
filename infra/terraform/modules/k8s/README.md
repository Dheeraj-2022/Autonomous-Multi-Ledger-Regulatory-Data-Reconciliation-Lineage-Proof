# k8s

Managed Kubernetes for the services, Temporal workers and the workbench. Workloads are
deployed with Helm (`infra/helm`), not from this module. Owner: the deployment layer.
L00: interface only, never applied.

| Variable | Type | Default | Rule |
|---|---|---|---|
| `cluster_version` | string | (required) | `1.NN` |
| `node_pools` | map(object({instance_type, min_size, max_size})) | (required) | at least one pool; whole numbers, 0 ≤ min ≤ max, max ≥ 1 |

Planned outputs: `cluster_endpoint`, `cluster_ca_certificate`, `oidc_issuer_url`.
