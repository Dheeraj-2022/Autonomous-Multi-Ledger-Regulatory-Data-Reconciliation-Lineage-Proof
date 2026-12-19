# Contract: run record (`run.json`), version 1

`lp-chaos generate` (and `generate()`) writes `run.json` at the dataset root, **last**: a
dataset without it is incomplete. It is canonical JSON (RFC 8785) plus a final `\n`.

Amendment A3: it holds hashes, configs and the seed only. It holds **no label
information**, no timestamp, no host name and no absolute path, so one
`(seed, rows, config)` gives the same bytes on every machine with the same lockfile.

| Key | Meaning |
|---|---|
| `schema_version` | `run.v1` |
| `generator` | `{package, version}` of `ledgerproof-testing`. |
| `seed`, `rows` | The generator inputs. |
| `evidence` | Whether documents were rendered (`--evidence all`). The worker count is not recorded: it changes no byte. |
| `configs.generator` | `{id, version, sha256}` of `run/generator.config.yaml`, the *effective* config (CLI overrides included). |
| `configs.tolerances` | `{id, version, sha256}` of `run/tolerances.config.yaml`. |
| `files` | `{posix relpath: sha256}` of every file except `run.json`, sorted. |
| `dataset_sha256` | Tree hash of `ledgers/`, `reference/`, `manifest/` and `run/`. Stable across platforms (plan R7). |
| `evidence_sha256` | Tree hash of `evidence/`. Stable per platform and lockfile only (PDF and PNG bytes depend on zlib builds). |
| `output_sha256` | Tree hash of every file but `run.json`. |

A tree hash is `sha256(canonical_bytes([[relpath, sha256], ...]))`, with the pairs sorted by
relpath (`chaos_generator/treehash.py`). An empty tree hashes `[]`.

Any change to a key, its meaning or the hash recipe is a new contract version.
