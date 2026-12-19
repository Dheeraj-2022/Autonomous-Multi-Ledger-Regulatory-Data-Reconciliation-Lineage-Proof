# ADR-0003: Canonical JSON and the canonical Decimal form

- **Status:** Accepted (L00, 2026-12-13)
- **Deciders:** project owner (plan approval), principal engineer
- **Canonical form id:** `lp-c14n/1` (`ledgerproof.core.canonical.CANONICAL_FORM_VERSION`)

## Context

I-5 chains every raw blob, canonical row, match, break, agent trace, verdict and human
decision as `row_hash = SHA-256(prev_hash || canonical_json(payload) || created_at_iso)`.
An auditor must be able to recompute any hash years later, on another OS and in another
language, from the stored payload alone. Any byte-level ambiguity therefore makes the chain
unverifiable. Sources of ambiguity include key order, whitespace, string escaping, number
spelling, timezone and precision of timestamps, and `1.10` vs `1.1`.

CLAUDE.md §2 fixes the outline: RFC 8785 (JCS), Decimals as strings, UTC timestamps with
microseconds and a `Z` suffix, one function `canonical_bytes()`. This ADR fixes the details.

## Options considered

1. **`json.dumps(sort_keys=True, separators=(",", ":"))`.** It sorts by code point, not
   UTF-16 code unit, so it diverges from RFC 8785 for keys above U+FFFF mixed with
   U+E000..U+FFFF. It serializes floats with Python `repr`, accepts `NaN`, and silently
   accepts any `__str__`-able key. Rejected.
2. **Third-party JCS package.** It would add a dependency on the most audit-critical
   function. The available packages accept floats in domain payloads, so the I-1 float ban
   would need a wrapper anyway. Rejected.
3. **Own implementation (~300 lines) proven against the RFC's own vectors.** Chosen.

## Decision

One module, `ledgerproof.core.canonical`, with one serializer and two entry points.

### `canonical_bytes(value)`: domain values, the input to every Ledgerproof hash

| Python value | Canonical JSON |
|---|---|
| `None`, `True`, `False` | `null`, `true`, `false` |
| `int` (not `bool`) | decimal integer. Must be within ±(2⁵³−1) (I-JSON), otherwise `CanonicalizationError`. Larger counts or ids travel as strings. |
| `str` | JSON string with RFC 8785 §3.2.2.2 escaping: `\b \t \n \f \r \" \\`, other C0 controls as lowercase `\u00xx`, everything else literal UTF-8. Lone surrogates are rejected. |
| `Decimal` | **string**, value-based canonical form (`canonical_decimal_str`): plain notation, never an exponent, no trailing fractional zeros, `-0` → `"0"`. `1.10` and `1.1` hash the same. NaN/sNaN/Infinity are rejected, and so are exponents beyond 10^±1000 (amendment 2026-12-19). |
| `datetime` | string `YYYY-MM-DDTHH:MM:SS.ffffffZ`: converted to UTC, always 6 fractional digits, year zero-padded to 4. **Naive datetimes are rejected.** Values that overflow when converted to UTC are rejected. |
| `date` | string `YYYY-MM-DD` |
| `UUID` | lowercase hyphenated string |
| `Enum` | its `.value`, canonicalized recursively (`StrEnum` gives a string, `IntEnum` an int) |
| `Money` | `{"amount": <canonical Decimal string>, "currency": <ISO code>}` |
| `Mapping` | object. Keys must be `str` (a `StrEnum` key contributes its value). Members are sorted by UTF-16 code units (RFC 8785 §3.2.3). Duplicate keys are rejected. |
| any other `Sequence` (`list`, `tuple`, ...) | array, order preserved |
| `float`, `Fraction`, `complex`, any other `numbers.Number` | **rejected** (`UnsupportedTypeError`, I-1) |
| `bytes`, `bytearray`, `memoryview`, `set`, `time`, anything else | **rejected**. Binary content is hashed directly with `sha256_hex` and referenced by digest. |

Nesting deep enough to exhaust the interpreter stack raises `CanonicalizationError`, not
`RecursionError`.

### `jcs_canonicalize(json_text)`: arbitrary JSON text, for conformance and third parties

- Full RFC 8785 over UTF-8 JSON text. A BOM is invalid JSON and is rejected.
- Numbers are IEEE-754 doubles **because the RFC defines them that way**. They are rendered
  with ECMAScript `Number.prototype.toString`: the shortest round-trip digits via `repr`,
  then the ES6 placement rules.
- I-JSON violations are rejected: duplicate keys, lone surrogates, `NaN`/`Infinity`
  literals, and doubles that overflow.
- This is the only binary-float path in product source. It carries a scoped
  `# nosemgrep: lp-float-ban` with its reason and never handles money: domain payloads go
  through `canonical_bytes`. Its uses are verifying third-party JCS signatures and proving
  conformance.

### Hashing

`ledgerproof.core.hashing.sha256_hex(data: bytes)` accepts only immutable `bytes`, never
`str`, because an implicit text encoding would be a silent variation.
`sha256_file_hex(path)` streams a file. Both return lowercase hex.

## Evidence

- `libs/core/tests/vectors/rfc8785/`: the six cyberphone/json-canonicalization test files,
  input → byte-exact output. That is the RFC author's reference set at commit
  `32a48195b9b20fe67b1795e39e4509f14d860b45`, Apache-2.0, with NOTICE.
- All 26 rows of RFC 8785 Appendix B. Each finite row is fed in three spellings (`repr`,
  `%.17e`, `%.25g`). The NaN and Infinity rows must raise.
- One-off cross-check during L00 Task 4: 300,000 random doubles (all exponent ranges)
  rendered identically to V8's `JSON.stringify` (Node 22.17.0), with 0 mismatches. This
  is not a committed test, to avoid a Node dependency in pytest.
- Mutation checks: a code-point key sort fails the `weird` vector, and shifted ES6
  thresholds fail Appendix B rows.
- Hypothesis: any JSON-shaped tree of safe values is a fixed point of `jcs_canonicalize`,
  and a float at any depth is rejected.

## Consequences

- **The canonical form is frozen as `lp-c14n/1`.** Any change to output bytes (a new
  supported type, a different Decimal or datetime spelling) breaks verification of every
  existing hash. It needs a new form id, a new ADR, and records that state which form
  hashed them. `test_canonical_form_version_is_pinned` and the vector tests make an
  accidental change fail CI.
- **Decimal scale is not part of the hash.** `Decimal("12.50")` and `Decimal("12.5")` are
  the same value and the same hash. If presentation scale matters to a record, it must be
  an explicit field (for example the currency's minor units), not an accident of the
  `Decimal` exponent.
- **Naive datetimes cannot be hashed.** Every timestamp must carry a timezone at the
  boundary, which forces I-3 `valid_time`/`system_time` to be explicit instants.
- **Integers above 2⁵³−1 must be strings.** This matches what JavaScript and most JSON
  consumers can represent exactly.
- Callers needing a hashable view of a Pydantic model use `model_dump(mode="python")` and
  pass the result to `canonical_bytes`. A float field there fails loudly, as intended.

## Amendment 2026-12-19: exact normalization and an exponent bound for Decimals

**Context.** The L00 whole-branch review (plan A11) found that `canonical_decimal_str`
normalized in a context that inherited Python's default `Emin` (−999,999). So
`Decimal("1E-1000000")` underflowed silently to `"0"` and hashed exactly like zero. That is
a collision in the I-5 primitive, and a hostile CSV cell could trigger it. `1E+1000000`
also raised a bare `decimal.Overflow` instead of `CanonicalizationError`.

**Decision.**
- Normalization runs with unbounded exponents (`MIN_EMIN`/`MAX_EMAX`). `Inexact`,
  `Rounded`, `Subnormal`, `Underflow` and `Overflow` are trapped, so it is exact or it
  raises.
- A Decimal whose normalized exponent is below −1000, or whose most significant digit is
  above 10¹⁰⁰⁰, has **no canonical form**. `canonical_decimal_str` raises `ValueError` and
  `canonical_bytes` raises `CanonicalizationError`. The bound is `MAX_DECIMAL_EXPONENT`.
  Without it, a cell such as `1E+999999999` would expand into a gigabyte-long string.

**Consequences.** Every value inside the bound keeps its exact `lp-c14n/1` bytes, so the
form id is unchanged. No hash was ever recorded outside the bound, because the audit chain
starts in L01. Ledger values (NUMERIC(38,10), 10⁻¹⁰..10²⁸) are far inside the bound.
Pinned by `test_canonical_decimal_exact_at_the_exponent_bound`,
`test_canonical_decimal_rejects_beyond_the_exponent_bound` and
`test_canonical_bytes_never_collides_a_tiny_value_with_zero`.
