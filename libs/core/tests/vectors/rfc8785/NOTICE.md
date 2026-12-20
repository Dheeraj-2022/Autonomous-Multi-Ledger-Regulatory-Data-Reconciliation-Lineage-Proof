# RFC 8785 (JCS) test vectors

- `input/*.json`, `output/*.json`: copied byte-for-byte from
  https://github.com/cyberphone/json-canonicalization (`testdata/`), commit
  `32a48195b9b20fe67b1795e39e4509f14d860b45`, by the RFC 8785 co-author Anders Rundgren.
  Apache License 2.0 (see `LICENSE`).
- `appendix_b.json`: machine-extracted from RFC 8785 Appendix B, "Number Serialization
  Samples" (https://www.rfc-editor.org/rfc/rfc8785.txt). `json: null` marks NaN/Infinity,
  which MUST be rejected.

These files are marked `binary` in `.gitattributes`: they must stay byte-exact.
