# RFC 6962 / RFC 9162 Merkle tree test vectors

- Source: https://github.com/transparency-dev/merkle, commit
  `6287513ca898db91fa5e4b151c7a4622714dac2c`.
- Licence: Apache License 2.0 (see `LICENSE`, copied from that commit). The upstream repository has
  no `NOTICE` file.
- Copyright line of `testonly/constants.go`: "Copyright 2019 Google LLC. All Rights Reserved."
  The files under `testdata/inclusion/` carry no header of their own.
- `rfc6962_ct.json` is a converted copy, not the original files. `convert.py` makes it:
  `LeafInputs`, `EmptyRootHash` and `RootHashes` from `testonly/constants.go`, and every probe under
  `testdata/inclusion/`. Go hex literals and base64 fields become lowercase hex, field names are
  renamed and `wantErr` is inverted to `valid`. No value is changed. Probes are in
  case-insensitive order of their relative path, folder by folder, on every platform.

To re-derive it, check out the commit above and run
`uv run --frozen python -I convert.py <checkout> rfc6962_ct.json`.

`.gitattributes` marks the JSON vectors and `LICENSE` as `binary`: they must stay byte-exact. The
scripts and this notice follow the repository's text rule.
