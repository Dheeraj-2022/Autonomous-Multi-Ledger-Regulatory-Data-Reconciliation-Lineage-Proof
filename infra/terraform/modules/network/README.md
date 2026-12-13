# network

Private network for the platform, spread across at least two availability zones.
Owner: the deployment layer. L00: interface only, never applied.

| Variable | Type | Default | Rule |
|---|---|---|---|
| `name` | string | (required) | 3–31 chars, lowercase letters, digits, hyphens; starts with a letter |
| `cidr_block` | string | (required) | valid IPv4 CIDR, prefix /16 to /24 |
| `availability_zones` | list(string) | (required) | at least two, all distinct |
| `tags` | map(string) | `{}` | applied to every resource |

Planned outputs: `network_id`, `private_subnet_ids`.
