# L01 Source Connectivity and Trusted Ingestion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status:** approved 2026-12-23, Phase 1 in progress. All six decisions are settled: P1, P2, P4, P5 and P6 accepted; for P3 the owner chose PostgreSQL, so Task 8 builds that connector.

**Goal:** Capture each ledger close at one declared cut, prove it is complete and unchanged, and hand Layer 02 a signed, masked snapshot.

**Architecture:** Temporal workflows (Python) drive isolated driver processes that read a source, land its original bytes encrypted and write-once, decode them in a sandboxed child process, compare them with the source's own totals, then seal a signed Merkle manifest. Postgres holds the authoritative run state as append-only rows. The per-record CPU work sits behind a process boundary, so a Rust version can replace the Python one if it wins a benchmark.

**Tech Stack:** Python 3.12, Temporal, Postgres 16, S3-compatible storage with Object Lock, pyarrow 26.0.1, DuckDB 2.0.1, FastAPI. Rust for the record core only, decided in Task 12.

**Spec:** [L01-spec.md](L01-spec.md) (the brief; `AT-n` is its acceptance test *n*), [design.md](../layer-01/design.md), [decisions-and-questions.md](../layer-01/decisions-and-questions.md) (section 0 wins over later sections).

---

## 1. Decisions for you

| # | Decision | Default if you just say "approved" |
|---|---|---|
| **P1** | **Rust.** Python everywhere, except that Rust may replace the record core if it passes Task 12: identical output, at least 5 times faster per core, and at least 1.5 times faster for a whole capture. If it fails any of these, Rust is dropped | Accepted. This is my reading of your condition |
| **P2** | **Existing services.** `lp-api`, the generator and `lp-verify` stay in Python. Layer 01 does not change their speed, and L00's golden data depends on their exact output | Accepted |
| **P3** | **Oracle Database Free image** for Task 8. You must accept Oracle's licence terms yourself; CI would pull it too | **Decided by the owner on 2026-12-23: PostgreSQL, not Oracle.** The Oracle image is not used. Phase 1 therefore proves the pipeline, but not an Oracle cut or Oracle numbers |
| **P4** | **Rust 1.100.1 container** for Task 12 only. Nothing is installed on Windows | **Approved by the owner on 2026-12-23**, for the Task 12 comparison |
| **P5** | **Branch** `layer/L01-ingestion`, created from `feat/L00-workbench` (PR #2 is still open), rebased on `main` once that merges. One commit per task. No push without your go-ahead. Your uncommitted change to `docs/STATUS.md` stays out of these commits | Accepted |
| **P6** | **Later phases.** This plan details Phase 1 fully and fixes the scope, interfaces and tests of Phases 2 to 6. Each later phase gets its own step-level plan, for your approval, using what the previous phase taught us | Accepted |

## 2. Invariants touched

| Invariant | How | Guard |
|---|---|---|
| I-1 exact math | Totals use DuckDB `DECIMAL(38,0)` or Python integers. No model runs in this layer | Float ban, Task 2 and 9 tests |
| I-2 | No agent code here. `ledgerproof.investigator` still may not import a driver | Existing import contract |
| I-3 | Rows are only inserted. Reads take `as_of_valid` and `as_of_system` | Database grants, Task 5 tests |
| I-4 | A run is a Temporal workflow with idempotent activities | Replay test in Task 11, AT-1 in Phase 2 |
| I-5 | Every blob, manifest, decision and vault read goes to `audit_hash_chain` | Task 5 tests |

## Global Constraints

- Python `>=3.12,<3.13`; one root `uv.lock`; `mypy --strict`; Pydantic v2 at every boundary; no `Any` in public signatures.
- `float` is banned in `services/*/src` and `libs/*/src`. No wall-clock reads outside `ledgerproof.core.clock`.
- Amounts have at most 38 significant digits and are stored as `DECIMAL(38,0)` plus a scale. Never write a Parquet decimal wider than 38 digits: DuckDB 2.0.1 reads it as `DOUBLE`.
- JSON is hashed only through `ledgerproof.core.canonical.canonical_bytes()` (`lp-c14n/1`).
- No PII, secret or raw value in logs, errors, events, Temporal history or fixtures. Errors carry identifiers and reason codes.
- Every I/O call has a timeout. Every queue and batch has a maximum size.
- Images are pinned by digest, published ports bind to `127.0.0.1`, and secrets come from `tools/dev_env.py`.
- Never write to a source. Never mock the thing under test. No `skip` or `xfail`.
- Coverage: at least 90% on new code; 100% lines and branches on money, hash, proof and totals modules, which join `STRICT_FILES` in `tools/coverage_gate.py`.
- Test file names are unique across the repo: `test_ing_*.py`. Tests that need the L01 stack carry the marker `integration_l01`, never `integration`, so `make check` and `make gate-L00` never need the L01 stack.
- Commits follow Conventional Commits with **no attribution trailers**.
- Local datasets stay at 100K rows or fewer. Larger and fuzz runs go to CI. Any command over a minute streams to a log you can watch.
- Independent checks run in parallel, never fewer of them (section 7).

## Review Focus

Inputs the brief implies but does not list, most likely first. Each has a named test in the task that owns it.

1. **A closed period with no entries.** Expected: `COMPLETE` with zero records and a defined empty root, not an error or `UNPROVABLE`. Task 9, `test_empty_object_is_complete`.
2. **A native key that is null or repeated.** Paging by key would skip rows silently. Expected: the object is quarantined with `KEY_NOT_UNIQUE`. Task 8, `test_duplicate_key_is_refused`.
3. **Amounts with mixed scales in one column**, such as a PostgreSQL `NUMERIC` with no declared scale. Expected: totals align scales exactly. Task 9, `test_totals_align_mixed_scales`.
4. **Text with trailing spaces, line breaks or undecodable bytes.** Expected: original bytes kept, nothing trimmed or replaced. Task 4, `test_text_is_never_trimmed_or_replaced`.
5. **The cut expires while a run waits to retry.** Expected: `ABANDONED` and a new run, never rows from two cuts. Task 9, `test_lost_cut_never_mixes_rows`.

---

## 3. File structure (Phase 1)

```
config/schemas/snapshot-manifest.v1.schema.json, proof-bundle.v1.schema.json, source-contract.v1.schema.json
config/sources/sim_gl.v1.yaml                    schema contract for the simulated GL
docs/adr/0008..0010, docs/contracts/{snapshot-manifest,proof-bundle,raw-frame}.v1.md
infra/compose/docker-compose.l01.yml             ingest roles, buckets and the simulated source database
libs/testing/src/ledgerproof/testing/bank_simulator/{model,generate,faults,cli,load_postgresql}.py
services/ingestion/src/ledgerproof/ingestion/
  types.py  states.py  errors.py
  proof/{commit,merkle,manifest,bundle,signing,cli}.py      lpi-verify; imports only ledgerproof.core
  decode/{frames,protocol,reference,worker,client}.py       record core, Python reference
  contract/model.py
  connector/{base,host,client,conformance}.py   connectors/{postgresql,postgresql_keeper}.py
  store/{objects,crypto,kms,metadata,migrate}.py   store/migrations/0001_ingest.sql
  capture/{chunks,totals,seal,pipeline}.py
  activities.py
services/workflows/src/ledgerproof/workflows/ingest_run.py
tools/gates/l01.py   tools/bench_record_core.py
services/ingestion/record-core/                   Rust, only if Task 12 passes
```

New runtime dependencies, each with its reason: `psycopg` 3.3.10 (Postgres metadata and the PostgreSQL source; LGPL-3.0, used unmodified); `boto3` 1.45.7 (S3 with Object Lock and conditional writes); `cryptography` 51.0.1 (AES-GCM and ECDSA); `temporalio` 1.38.0 (workflows). `pyarrow`, `duckdb`, `pydantic`, `jsonschema` and `pyyaml` (reads the YAML source contracts) are already locked. Import contracts keep each driver in its own module: `boto3` only in `store/`, `psycopg` only in `store/` and `connectors/`, and any later source driver only in `connectors/`.

## 4. Data contracts

**Amount.** `{"unscaled": "-110", "scale": 2, "currency": "INR"}` with `|unscaled| < 10^38` and `0 <= scale <= 38`. For a SQL source, `scale` is the column's declared scale, or 0 if that is negative. If none is declared, it is the number of decimals returned.

**`raw-frame/1`** (SQL records). `u32be body length`, `u16be column count`, then one entry per column: `0x00` null, `0x01` + `u32be length` + bytes for a value, `0x02` missing.

**Commitments.** `||` is concatenation; integers are `u64be`.

```
batch_key  = SHA256(canonical_bytes({"t":"lp/l01/batch/1", tenant, entity, source, ledger, object, period, close_epoch, cut{kind,value}}))
K_batch    = KMS.mac("lp/l01/batch-salt/1" || batch_key)
salt_i     = HMAC(K_batch, "lp/l01/salt/1" || i)
commitment = HMAC(salt_i, "lp/l01/rec/1" || original_bytes)
key_commit = HMAC(salt_i, "lp/l01/key/1" || native_key)
entry_i    = canonical_bytes({"t":"lp/l01/leaf/1","pos":i,"key":hex(key_commit),"schema":fingerprint,"commitment":hex(commitment)})
leaf_i     = SHA256(0x00 || entry_i)      node = SHA256(0x01 || left || right)      empty root = SHA256("")
signature  = ECDSA-P256-SHA256("lp/l01/manifest/1\n" || canonical_bytes(manifest))
```

Tree shape and inclusion proofs follow RFC 9162 sections 2.1.1 and 2.1.3. The cut is part of the batch key, so AT-1 compares two runs pinned to the same cut.

**Record envelope (F6).** Each typed Parquet row carries `_lp_pos`, `_lp_native_key`, `_lp_chunk`, `_lp_offset`, `_lp_length` and `_lp_commitment`. The facts shared by a whole batch (source, object, cut, versions, schema fingerprint, identity, capture time) are in the manifest. A field is located by the record's offset plus its position in the schema contract.

**`snapshot-manifest.v1`.** `tenant_id, legal_entity, source_id, ledger, period, close_epoch, snapshot_version, supersedes, prev_manifest_sha256, cut{kind,value,strength}, status, acting_identity{kind,subject}, capture{from,to}, software{connector,decoder,record_core}, batches[], release, signing_key{id,class}`. Each batch has `object, batch_key, contract_version, schema_fingerprint, record_count, merkle_root, capture_log_sha256, typed{decoder_version, logical_sha256}, completeness, control_totals[], quarantined`. `signing_key.class` is `kms` or `dev-key`.

**`proof-bundle.v1`.** Manifest, signature, public key, schema contract, and for one record: `object, pos, salt, native_key, original_bytes, path[]`.

**`lpi-verify` exit codes.** `0` verified, `1` failed (names the batch), `2` key not trusted or bad usage.

**Audit chain.** `row_hash = SHA256(prev_hash_hex || canonical_payload || created_at_iso)`, one chain per tenant, first `prev_hash_hex` is 64 zeros. Payloads carry `"t":"lp/audit/<kind>/1"`.

---

## 5. Phase 1 tasks: a thin slice from source to verified snapshot

Phase 1 ends at `SEALED`. Nothing is published to Layer 02 until masking exists in Phase 4.

Each task follows the same cycle: write the listed tests, run them and see them fail for the stated reason, implement, run them again until they pass, run the parallel checks in section 7, commit.

### Task 1: Decisions, skeleton and guards

**Files:** Create `docs/adr/0008-l01-language-split.md`, `0009-l01-proof-format.md`, `0010-l01-append-only-storage.md`. Modify `.claude/claude.md`, `docs/adr/0006-*.md`, `services/{ingestion,lineage}/README.md`, `services/ingestion/pyproject.toml`, `uv.lock`, `.importlinter`, `tools/coverage_gate.py`, `pyproject.toml` (marker), `Makefile`. Test `tools/tests/test_tools_import_contracts.py`, `test_tools_coverage_gate.py`.

**Interfaces:** Produces three import contracts: `l01-driver-isolation` (drivers only in the modules named in section 3), `l01-verify-standalone` (`ingestion.proof` imports only `ledgerproof.core`), `l01-no-llm` (no model SDK in `ledgerproof.ingestion`).

- [ ] **Step 1:** Add one failing canary test per contract, using the file's existing `_canary` helper with a planted violation: `test_l01_driver_isolation_bites`, `test_l01_verify_standalone_bites`, `test_l01_no_llm_bites`. Each expects `BROKEN`.
- [ ] **Step 2:** Run `uv run --frozen pytest tools/tests/test_tools_import_contracts.py -v`. Expected: three failures, "no section".
- [ ] **Step 3:** Create the branch (P5), add the dependencies with `uv add --package ledgerproof-ingestion`, and add the three contracts.
- [ ] **Step 4:** Write the ADRs. 0008: P1 and the Task 12 rule. 0009: section 4's proof format, and why the leaf stays canonical JSON (one hash form everywhere; a binary leaf would more than halve the Python cost, measured 71 against 31 microseconds per record). 0010: insert-only tables and Layer 01 creating `audit_hash_chain`.
- [ ] **Step 5:** Amend `CLAUDE.md`: section 0 allows Rust for the L01 record core under ADR-0008; section 4 adds `services/ingestion/record-core`; the brief's layer numbers are adopted. ADR-0006's exemption now ends with Layer 02.
- [ ] **Step 6:** Register the marker `integration_l01` and exclude it from `make test`. Add `make test-integration-L01`. In `tools/coverage_gate.py`, list the modules that only the L01 stack can exercise (`connectors/`, `store/metadata.py`, `store/objects.py`, `store/migrate.py`): `make test` reports them without counting them, and `gate-L01` holds them to 90% with all L01 tests run together. Test: `test_stack_only_modules_are_counted_by_gate_l01`.
- [ ] **Step 7:** Run `make lint-host typecheck` and `make audit`. Expected: 13 contracts kept, 0 broken; no new vulnerability.
- [ ] **Step 8:** Commit `docs(adr): L01 language split, proof format and append-only storage`.

### Task 2: Amounts, identifiers and run states

**Files:** Create `types.py`, `states.py`, `errors.py`. Test `services/ingestion/tests/test_ing_amount.py`, `test_ing_states.py`.

**Interfaces:** Produces
- `Amount(unscaled: int, scale: int, currency: str)`, `Amount.from_text(text: str, currency: str, scale: int | None) -> Amount`, `.to_text() -> str`, `.to_canonical() -> dict[str, str | int]`
- Newtypes `TenantId, LegalEntity, SourceId, ObjectName, Ledger, Period, CloseEpoch`
- Enums `RunState`, `Completeness{COMPLETE, INCOMPLETE, UNPROVABLE}`, `CutStrength{SNAPSHOT, QUIESCED, HIGH_WATER}`, `Independence{LEDGER_BALANCE, FILE_TRAILER, SOURCE_AGGREGATE}`, `ReasonCode`
- `LEGAL_TRANSITIONS: Mapping[RunState, frozenset[RunState]]`, `assert_transition(a, b) -> None`
- `IngestError(code: ReasonCode, **ids: str)`: the message holds the code and identifiers only

- [ ] **Step 1:** Write the tests.

```python
@pytest.mark.parametrize(
    ("text", "scale", "unscaled"),
    [
        ("9" * 38, 0, int("9" * 38)),
        ("-0.01", 2, -1),
        ("1.1", 2, 110),  # some drivers drop the zero
        ("1234", 0, 1234),
        ("-5.125", 3, -5125),
        ("0", 2, 0),
    ],
)
def test_amount_round_trip(text, scale, unscaled):
    ...
    # unscaled matches, and from_text(to_text()) is identical


@pytest.mark.parametrize("bad", ["9" * 39, "1E5", "NaN", "", " 1", "1,0", "0x1", "\u0661"])
def test_amount_refuses(bad): ...  # IngestError AMOUNT_UNREPRESENTABLE, value not in message
def test_text_wider_than_declared_scale_is_refused(): ...  # "1.234" at scale 2 raises; never rounds
def test_scale_is_part_of_identity():
    assert Amount(110, 2, "INR") != Amount(11, 1, "INR")


def test_every_transition_is_legal_or_raises(): ...  # all pairs, against design.md section 2
def test_error_text_never_contains_the_value(): ...
```

- [ ] **Step 2:** Run `uv run --frozen pytest services/ingestion/tests -v`. Expected: import errors.
- [ ] **Step 3:** Implement. Parse with one anchored ASCII pattern, `^-?[0-9]+(\.[0-9]+)?$`, and integer arithmetic. Do not use `Decimal`, whose default context rounds at 28 digits.
- [ ] **Step 4:** Add a Hypothesis round trip over all 38-digit values and scales 0 to 38. Expected: pass.
- [ ] **Step 5:** Commit `feat(ingestion): exact amounts, identifiers and run states`.

### Task 3: Commitments, Merkle tree and inclusion proofs

**Files:** Create `proof/commit.py`, `proof/merkle.py`. Test `test_ing_commit.py`, `test_ing_merkle.py`.

**Interfaces:** Produces `batch_key(scope: BatchScope) -> bytes`, `record_salt(k_batch: bytes, pos: int) -> bytes`, `leaf_entry(salt: bytes, pos: int, native_key: bytes, schema: str, raw: bytes) -> bytes`, `merkle_root(entries: Iterable[bytes]) -> bytes`, `inclusion_path(leaf_hashes: Sequence[bytes], index: int) -> list[bytes]`, `verify_inclusion(leaf_hash, index, size, path, root) -> bool`.

- [ ] **Step 1:** Write the tests.

```python
def test_empty_root():
    assert merkle_root([]) == hashlib.sha256(b"").digest()


def test_known_shape_of_five(): ...  # equals n(n(n(a,b),n(c,d)),e) written out by hand from RFC 9162 2.1.1
@given(st.integers(1, 200), st.data())
def test_every_leaf_proves_and_nothing_else_does(size, data):
    ...
    # the right path verifies; a changed leaf, index, size, path node or root fails


def test_leaf_cannot_pose_as_node(): ...  # 0x00 and 0x01 prefixes
def test_swapped_records_change_root(): ...
def test_same_bytes_at_two_positions_have_different_commitments(): ...
def test_frozen_vectors(): ...  # committed vectors/leaf_v1.json; a change needs a new version
```

- [ ] **Step 2:** Run them. Expected: import errors.
- [ ] **Step 3:** Implement exactly as in section 4. Compute the root as a stream, holding at most one hash per tree level.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Commit `feat(ingestion): keyed record commitments and RFC 9162 Merkle proofs`.

### Task 4: Raw frames and the sandboxed record core

**Files:** Create `decode/{frames,protocol,reference,worker,client}.py`, `contract/model.py`, `config/sources/sim_gl.v1.yaml`, `docs/contracts/raw-frame.v1.md`. Test `test_ing_frames.py`, `test_ing_record_core.py`.

**Interfaces:**
- Consumes `Amount` and `leaf_entry`.
- Produces `encode_frame(columns: Sequence[bytes | None | Missing]) -> bytes`, `iter_frames(data: bytes) -> Iterator[RecordSpan]`.
- `SourceContract` (Pydantic): `object`, `version`, `fields[{name, type, nullable, scale, currency_field, pii_class, role}]`, `native_key`, `fingerprint`. A field without `pii_class` loads as `SENSITIVE`.
- `RecordCore` protocol: `decode(chunk: bytes, contract: SourceContract) -> DecodeResult` and `commit(chunk: bytes, spans, k_batch: bytes, start: int, schema: str) -> list[bytes]`.
- `DecodeResult` has Arrow `rows`, `spans`, and `rejects[{pos, code}]`.
- `ProcessRecordCore(argv, timeout_s, max_rss_bytes)` runs the decoder as a child process over stdin and stdout.

- [ ] **Step 1:** Write the tests.

```python
def test_null_empty_zero_missing_distinct(): ...  # four inputs give four different typed results
def test_text_is_never_trimmed_or_replaced(): ...  # "a  ", "a\r\nb", b"\xff\xfe" keep their bytes; the last is rejected
def test_spans_must_tile_the_chunk(): ...  # a gap or overlap raises SPANS_DO_NOT_TILE in the parent
def test_bad_record_is_rejected_and_neighbours_survive(): ...
def test_worker_crash_timeout_and_oversize_give_reason_codes(): ...  # DECODER_CRASHED / _TIMEOUT / _OVERSIZE
def test_worker_environment_has_no_credentials(): ...  # the child sees an empty environment
def test_duckdb_reads_amounts_as_decimal(): ...  # typeof() is DECIMAL(38,0) and values are equal
@given(st.binary(max_size=4096))
def test_iter_frames_never_raises_unexpected(data): ...  # only IngestError
```

- [ ] **Step 2:** Run them. Expected: import errors.
- [ ] **Step 3:** Implement. The parent checks that spans cover the chunk exactly, so a compromised decoder cannot hide bytes. `commit` runs in the trusted process and never in the decoder. Phase 4 adds the network and system-call sandbox on Linux.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Commit `feat(ingestion): raw-frame/1 and an isolated reference record core`.

### Task 5: Metadata schema, tenancy and audit chain

**Files:** Create `store/migrations/0001_ingest.sql`, `store/migrate.py`, `store/metadata.py`, `infra/compose/docker-compose.l01.yml` (one-shot `ingest-roles`). Modify `tools/dev_env.py`, `tools/stack.py` (accept a second compose file), `Makefile` (`pull-L01`, `up-L01`, and the new compose file in `lint-host`). Test `test_ing_metadata.py` (`integration_l01`).

**Interfaces:** Produces the tables of design section 5; roles `ingest_owner` and `ingest_app`; `MetadataStore(dsn, tenant: TenantId)` with `append_event(run, seq, state)`, `record_chunk(...) -> bool` (false when it already exists), `current_run(...)`, `append_audit(kind, payload) -> str`, `chain_is_intact() -> bool`; and `run_current`, a view that takes `as_of_system`.

- [ ] **Step 1:** Write the integration tests. They run against a separate `ledgerproof_l01_test` database.

```python
def test_app_role_cannot_update_delete_or_truncate(): ...  # every table in the schema, listed from the catalog
def test_every_table_has_forced_rls(): ...  # from pg_class, so a new table cannot be forgotten
def test_other_tenant_sees_nothing(): ...
def test_no_tenant_set_sees_nothing(): ...
def test_illegal_transition_is_rejected_by_the_database(): ...
def test_two_writers_cannot_both_append_the_same_sequence(): ...
def test_audit_chain_does_not_fork(): ...  # 8 threads x 25 appends: 200 rows, intact
def test_audit_chain_detects_an_edited_row(): ...  # edited as the owner, with the trigger disabled
def test_as_of_system_returns_the_earlier_state(): ...
def test_python_and_sql_transition_tables_agree(): ...
```

- [ ] **Step 2:** Run `make up up-L01` then `uv run --frozen pytest services/ingestion -m integration_l01 -v`. Expected: the schema does not exist.
- [ ] **Step 3:** Implement. `audit.append()` is a `SECURITY DEFINER` function that takes the per-tenant advisory lock (C-3), reads the last hash and inserts. Direct inserts are revoked. The tenant comes from the `ledgerproof.tenant_id` setting. The one-shot creates roles idempotently, so existing volumes are kept.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Commit `feat(ingestion): append-only run metadata, row-level security and audit chain`.

### Task 6: Encrypted write-once landing zone

**Files:** Create `store/{objects,crypto,kms}.py`. Modify `infra/compose/docker-compose.l01.yml` (the two new buckets). Test `test_ing_objects.py` (`integration_l01`), `test_ing_crypto.py`.

**Interfaces:** Produces `Kms` protocol (`mac`, `wrap_key`, `unwrap_key`, `sign`, `public_key`), `DevKms` (`key_class == "dev-key"`), `ObjectStore` protocol (`put_once(key, data, retain_until) -> PutOutcome{CREATED, EXISTS}`, `get`), `seal_chunk(plain, dek, aad) -> bytes`, `open_chunk(...)`, `land_chunk(store, kms, scope, seq, raw) -> LandedChunk`.

- [ ] **Step 1:** Write the tests. The first two settle an `UNVERIFIED` item, so they run before any code depends on them.

```python
def test_second_put_same_key_refused(): ...  # If-None-Match: * gives 412
def test_minio_refuses_delete_of_a_locked_version(): ...
def test_landing_twice_returns_exists_and_checks_content(): ...
def test_same_position_with_different_bytes_is_cut_violated(): ...
def test_ciphertext_moved_to_another_path_does_not_open(): ...  # the path is authenticated data
def test_object_names_reveal_no_plain_hash(): ...
def test_dev_kms_refuses_production_mode(): ...
```

- [ ] **Step 2:** Run them. Expected: the first two tell us whether MinIO behaves like S3. If either fails, **stop and report**; do not write a workaround.
- [ ] **Step 3:** Implement: AES-256-GCM, one data key per batch wrapped by the KMS, a random nonce per chunk, governance-mode retention locally.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Commit `feat(ingestion): encrypted write-once landing zone behind storage and KMS interfaces`.

### Task 7: Bank simulator

**Files:** Create `libs/testing/src/ledgerproof/testing/bank_simulator/{model,generate,faults,cli}.py`. Test `libs/testing/tests/test_banksim.py`.

**Interfaces:** Produces `simulate(seed: int, lines: int, faults: frozenset[Fault]) -> SimLedger`, with journal lines, period balances and period status. `Fault{DROP_ROW, WRONG_TOTAL, NO_TOTALS, DUPLICATE_KEY, NULL_KEY, EMPTY_PERIOD}`; later phases add the rest of E7. Command `lpi-sim`.

- [ ] **Step 1:** Write the tests: `test_same_seed_same_bytes`, `test_debits_equal_credits_per_entity_and_currency`, `test_balances_equal_the_sum_of_lines`, `test_covers_zero_two_and_three_decimal_currencies` (JPY, INR, KWD), `test_includes_a_38_digit_amount`, `test_each_fault_changes_only_what_it_names`, `test_no_real_identifiers` (every name carries the prefix `SIM`).
- [ ] **Step 2:** Run them. Expected: import errors.
- [ ] **Step 3:** Implement with an integer-only generator, following `chaos_generator/rng.py`. Do not change `lp-chaos`.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Commit `feat(testing): deterministic bank simulator with injectable faults`.

### Task 8: Connector interface, isolated host and the first connector

**P3 is decided: PostgreSQL.** The simulated source is a separate `sim_bank` database on the stack's Postgres, with its own owner and read-only roles.

**Files:** Create `connector/{base,host,client,conformance}.py`, `connectors/{postgresql,postgresql_keeper}.py`, `bank_simulator/load_postgresql.py`. Modify `docker-compose.l01.yml`. Test `test_ing_conn_postgresql.py` (`integration_l01`), `test_ing_host.py`.

**Interfaces:** Produces

```python
class SourceConnector(Protocol):
    def capabilities(self) -> Capabilities: ...
    def health(self) -> Health: ...
    def check_read_only(self) -> ReadOnlyEvidence: ...  # raises CREDENTIAL_CAN_WRITE
    def describe(self, obj: ObjectName) -> SchemaDescription: ...
    def acquire_cut(self) -> Cut: ...
    def read_chunk(
        self, obj: ObjectName, cut: Cut, after: bytes | None, limit: int
    ) -> RawChunk: ...
    def control_totals(self, obj: ObjectName, cut: Cut) -> tuple[ControlTotal, ...]: ...
    def close_status(self, scope: CloseScope) -> CloseStatus: ...
    def release_cut(self, cut: Cut) -> None: ...
```

`HostClient` runs any connector in a child process and offers the same protocol. `conformance.run(connector_factory)` is the start of E6.

- [ ] **Step 1:** Write the tests.

```python
def test_numeric_is_always_fetched_as_text(): ...  # 38 digits, NUMERIC(18,2) and bare NUMERIC; no float seen
def test_reads_at_one_cut_ignore_later_writes(): ...
def test_chunks_resume_after_any_key(): ...  # same bytes whatever the restart point
def test_duplicate_key_is_refused(): ...  # also a null key: KEY_NOT_UNIQUE
def test_totals_use_a_separate_session_and_query(): ...
def test_write_is_refused_by_the_source(): ...  # AT-11: INSERT, UPDATE, DELETE, DDL, SELECT FOR UPDATE
def test_startup_rejects_writable_grant(): ...
def test_expired_cut_raises_cut_lost(): ...
def test_cut_survives_a_killed_host(): ...  # a new host reads the same bytes at the same cut
def test_driver_crash_is_contained(): ...  # killing the host gives SOURCE_HOST_CRASHED; the parent lives
def test_errors_contain_no_row_values_or_password(): ...
```

- [ ] **Step 2:** Run them. Expected: import errors.
- [ ] **Step 3:** Implement. Fetch every column as the server's own text bytes, with no driver conversion, and pin the session settings that change that text (`client_encoding`, `DateStyle`, `IntervalStyle`, `TimeZone`). Page by key, `WHERE key > :after ORDER BY key`, with text keys compared under `COLLATE "C"`. Grant `SELECT` on the named tables only. The cut is an exported snapshot, held open by a separate keeper process with a configurable maximum lifetime, so a killed host does not lose it; when the keeper ends, reads raise `CUT_LOST`. An open snapshot delays vacuum on the source, so document that cost next to the setting.
- [ ] **Step 4:** Run them. Expected: pass. Label the connector `TESTED: EMULATOR`.
- [ ] **Step 5:** Commit `feat(ingestion): connector interface, isolated host and read-only PostgreSQL connector`.

### Task 9: Capture and completeness proof

**Files:** Create `capture/{chunks,totals,pipeline}.py`. Test `test_ing_totals.py`, `test_ing_capture.py` (`integration_l01`).

**Interfaces:** Consumes Tasks 2 to 8. Produces `captured_totals(rows: pa.Table, contract) -> tuple[ControlTotal, ...]`, `judge(expected, captured) -> CompletenessVerdict`, and the idempotent steps `pin(run)`, `extract_next(run, obj) -> Progress`, `decode_chunk(...)`, `prove(run) -> Completeness`.

- [ ] **Step 1:** Write the tests.

```python
def test_dropped_row_is_incomplete(): ...             # AT-6; the verdict names object, entity and currency
def test_missing_totals_are_unprovable(): ...         # AT-7
def test_empty_object_is_complete(): ...
def test_totals_align_mixed_scales(): ...
def test_offsetting_errors_are_caught(): ...          # +100 and -100: debits and credits are checked separately
def test_partial_totals_never_give_complete(): ...    # a count with no sums is UNPROVABLE for a ledger object
def test_sum_beyond_38_digits_is_exact(): ...
def test_rejected_record_prevents_complete(): ...
def test_lost_cut_never_mixes_rows(): ...
@given(totals()) def test_judge_never_says_complete_on_any_difference(t): ...
```

- [ ] **Step 2:** Run them. Expected: import errors.
- [ ] **Step 3:** Implement. Sum in DuckDB over `DECIMAL(38,0)`, grouped by entity, currency, side and scale. DuckDB raises on overflow; only then sum in Python integers.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Commit `feat(ingestion): resumable capture and independent completeness verdict`.

### Task 10: Seal, proof bundle and `lpi-verify`

**Files:** Create `capture/seal.py`, `proof/{manifest,bundle,signing,cli}.py`, the two JSON Schemas and contract documents. Test `test_ing_seal.py` (`integration_l01`), `test_ing_verify.py`.

**Interfaces:** Produces `seal(run) -> SealedSnapshot`, which refuses anything but `COMPLETE` in Phase 1; `export_bundle(snapshot, object, pos) -> Path`; and the commands `lpi-verify record BUNDLE --trust-key SHA256` and `lpi-verify batch MANIFEST --landing DIR --trust-key SHA256`.

- [ ] **Step 1:** Write the tests.

```python
def test_flipped_byte_fails_and_names_the_batch(): ...  # AT-5, for each byte region of a chunk
def test_rebuild_typed_from_original_is_identical(): ...  # AT-15, by logical_sha256, not Parquet bytes
def test_bundle_verifies_with_no_network_or_database(): ...  # sockets blocked, clean directory
def test_bundle_reveals_nothing_about_neighbours(): ...  # no other salt, key or value in the file
def test_untrusted_key_is_never_verified(): ...  # exit code 2
def test_dev_key_needs_an_explicit_flag(): ...  # --allow-dev-key, and the output says so
def test_only_complete_seals(): ...
def test_manifest_chain_links_to_previous_for_the_source(): ...
def test_two_seals_cannot_share_a_predecessor(): ...
def test_verify_output_names_source_object_field_time_and_identity(): ...
def test_field_resolves_to_source_bytes(): ...
```

- [ ] **Step 2:** Run them. Expected: import errors.
- [ ] **Step 3:** Implement. The snapshot row, manifest hash, audit entry and `SEALED` event are one transaction. The manifest object is stored first under its own hash, so a crash in between leaves an unreferenced object and never a sealed row without its manifest.
- [ ] **Step 4:** Run them. Expected: pass.
- [ ] **Step 5:** Commit `feat(ingestion): signed snapshot manifests and the offline lpi-verify command`.

### Task 11: Workflow and the Phase 1 gate

**Files:** Create `services/workflows/src/ledgerproof/workflows/ingest_run.py`, `activities.py`, `tools/gates/l01.py`. Modify `Makefile`, `.github/workflows/ci.yml`, `tools/tests/test_tools_ci.py`, `services/api/src/ledgerproof/api/routes/meta.py` (its capability text says ingestion is "Not built"). Test `test_wf_ingest_run.py`, `tools/tests/test_tools_gate_l01.py`.

**Interfaces:** Produces `IngestRunWorkflow.run(RunRef) -> RunOutcome`. `RunRef` holds identifiers only. Commands `make gate-L01` and `make gate-L01 PHASE=1`.

- [ ] **Step 1:** Write the tests: `test_workflow_replays_from_recorded_history`, `test_history_contains_only_ids_and_hashes`, `test_activity_retried_after_success_changes_nothing`, `test_worker_killed_during_extract_gives_the_same_root` (one kill point here; Phase 2 covers all of them), and gate report tests modelled on `tools/tests` for L00.
- [ ] **Step 2:** Run them. Expected: import errors.
- [ ] **Step 3:** Implement the workflow and the gate. Gate steps: `images`, `stack`, `check`, `conformance`, `slice` (seed 7, 20,000 lines, `COMPLETE`, sealed, verified), `negative` (dropped row, flipped byte, no totals), `clean_verify` (`lpi-verify` on an exported bundle with networking off).
- [ ] **Step 4:** Run `make gate-L01 PHASE=1`. Expected: `PASS` in `out/gates/L01-report.json`.
- [ ] **Step 5:** Commit `feat(workflows): durable ingest run and the L01 Phase 1 gate`.

### Task 12: Does Rust earn its place?

**P4 is approved** (2026-12-23), so every step runs. The container is used only for this task.

**Files:** Create `tools/bench_record_core.py`, `services/ingestion/record-core/` (Rust: `Cargo.toml`, `Cargo.lock`, `src/`, `tests/`). Test `test_ing_record_core_parity.py`.

**Interfaces:** Consumes the `RecordCore` protocol. Produces the binary `lpi-record-core` with the same stdin and stdout protocol as `decode/worker.py`, selected by `record_core: python | rust` in config and recorded in the manifest.

- [ ] **Step 1:** Write the parity test. `test_rust_core_matches_python_reference` runs every existing Task 3 and 4 test and vector against both cores, plus 10,000 Hypothesis inputs. Every byte must match, including reason codes.
- [ ] **Step 2:** Write the benchmark, bounded to about a minute: five alternating runs of each core on the same 100,000 records, single core, reporting the median and the spread. Then one full capture with each core.
- [ ] **Step 3:** Build the Rust core in the pinned container, with `forbid(unsafe_code)`, clippy warnings as errors, `f32` and `f64` disallowed, `cargo audit` and `cargo deny`.
- [ ] **Step 4:** Apply the rule. **Keep Rust only if all three hold:** parity is exact; the record core is at least 5 times faster per core; a whole capture is at least 1.5 times faster.
- [ ] **Step 5:** Record the numbers, hardware and data volume in ADR-0008 and propose the performance targets the brief asks for. If Rust failed, delete the crate and say so.
- [ ] **Step 6:** Commit `feat(ingestion): Rust record core` or `docs(adr): keep the Python record core`.

**Phase 1 ends with a report:** what was built, evidence, deviations, known gaps, decisions needed, and an update to `docs/STATUS.md`.

---

## 6. Phases 2 to 6

Scope, interfaces and tests are fixed here. Steps come in each phase's own plan (P6).

| Phase | Builds | Key interfaces | Tests that must pass |
|---|---|---|---|
| **2** Triggers and recovery | Four close detectors; epochs; full resume; quarantine and replay (E3); outbox; named release of held batches | `detect(signal) -> LedgerCloseDetected`, `replay(item, contract_version)`, `release(batch, person, reason)`, `SnapshotSealed` | AT-1 at every transition, AT-2, AT-10, `mixed_signals_join_one_epoch`, `replay_twice_creates_no_duplicate`, `outbox_survives_crash`, `release_needs_person_and_reason` |
| **3** Decoding and drift | Copybooks, `COMP-3`, zoned, `REDEFINES`, `OCCURS DEPENDING ON`, EBCDIC pages; file connector; L00 `ledger-files.v1` and MT940; drift rules; override fields (E2) | `parse_copybook(text) -> Layout`, `compare(contract, description) -> Drift` | AT-3 and AT-4 for every decoder, AT-8, AT-15, `scale_change_held_for_review`, `rename_never_inferred`, `missing_override_fields_reported`, all L00 ledger files ingest `COMPLETE` |
| **4** Security. **Pause for your security review** | User and workload identity; vault; masking and tokens; handoff API; decoder sandbox on Linux; network policy | `IdentityProvider`, `SecretVault`, `mask(rows, contract)`, `/v1` read API with `as_of_valid` and `as_of_system` | AT-12, AT-13, AT-14 on every API and storage path, `unclassified_field_is_masked`, `vault_read_is_audited`, `egress_denied_by_default` |
| **5** Connectors | Fusion, Db2, Snowflake, SAP, SharePoint, mail; Oracle on premises (needs the owner's decision on a test system or the image); document safety (E8); source limits (E4) | Each implements `SourceConnector` | Conformance kit and AT-11 for each connector, `archive_bomb_refused`, `duplicate_keeps_every_location`, `blackout_and_cost_ceiling_respected` |
| **6** Operations and handoff | Post-close change detection (E1); readiness API (E5); remaining simulator faults (E7); load tests in CI; failure drills; metrics, alerts and a runbook for each alert; Layer 02 contract suite; SBOM and signed images | `recheck(period) -> SnapshotDiff`, `readiness(period)` | AT-9, `offsetting_changes_detected`, `absent_source_alerts`, contract suite in an environment without Layer 01 code, all 15 acceptance tests from a clean clone |

**Phase 4 security review list.**

- Object lock (R33, [ADR-0010](../adr/0010-l01-append-only-storage.md)): the local MinIO lets
  `lpi-app` shorten or remove a `GOVERNANCE` lock with the bypass header, and write-once depends
  on the client sending `If-None-Match`. Accepted for local and CI only. Before any production
  use, a test against real S3 must show that the application can neither shorten nor lift a
  lock, and that a plain PUT without `If-None-Match` cannot add a version. The policy will also
  need `s3:ListBucketVersions` there.
- **PostgreSQL write paths outside the read-only check (Task 8).** As `lpi_source_ro`, with
  `default_transaction_read_only` on, `pg_logical_emit_message` succeeds and writes to the WAL.
  The check also does not see other databases, `TEMP` granted through `PUBLIC`, or
  `SECURITY DEFINER` functions. Settle these before any real source is connected.
- **Operator guidance for a real source (Task 8).** The source's DBA must revoke the `lo_*`
  functions from `PUBLIC`. Otherwise the connector refuses the credential, which is the safe
  result, but the runbook must say so.
- **Decoder on Windows (Task 4, R31).** `kill()` ends only the venv redirector, so a stalled
  decoder can outlive its call. Production runs on Linux. Decide whether Windows needs a Job
  Object.
- **Credentials and tenancy (Tasks 5 and 6).**
  - The `ingest-roles` and `l01-init` one-shots put passwords in statement text or on a command
    line.
  - Tenant isolation rests on a session-settable setting.
  - MinIO grants `ListObjectVersions` under `s3:ListBucket`.
  - The `b-{batch_key[:32]}` object prefix is an unsalted hash of a guessable scope.

**What Phase 5 can honestly claim.** SAP, Fusion, Db2 for z/OS, SharePoint and mail need real test systems from a bank. Without them those connectors are labelled `NOT TESTED` or `TESTED: EMULATOR`, and I will not call Layer 01 done on that basis without your written acceptance. The `UNVERIFIED` items in the decisions document are settled at the start of the phase that needs them.

---

## 7. Gate commands

After every task, run these groups **at the same time**. They share no state. The last one needs `make up up-L01` and applies from Task 5 on:

```bash
uv run --frozen ruff check . && uv run --frozen ruff format --check . && uv run --frozen lint-imports --no-cache
uv run --frozen mypy
uv run --frozen pytest services/ingestion services/workflows -m "not slow and not integration_l01" -v
uv run --frozen python -m tools.semgrep
uv run --frozen pytest services/ingestion services/workflows -m "integration_l01 and not slow" -v
```

At the end of each phase and before any pull request, in this order, with output streamed to `out/gates/L01-gate.log`:

```bash
make bootstrap pull pull-L01
make up up-L01
make check
make gate-L01 PHASE=1
```

The phase is done only when this passes from a clean clone as well. `make gate-L00` must still pass.

---

## 8. Risks

| # | Risk | Response |
|---|---|---|
| R1 | MinIO may not enforce write-once the way S3 does | Tested first in Task 6; stop and report if it does not |
| R2 | PostgreSQL keeps a snapshot only while a session holds it open, and an open snapshot delays vacuum on the source | A keeper process with a maximum lifetime (Task 8); when it ends the run is `ABANDONED` and starts again at a new cut |
| R3 | The Python core and the Rust core share a wrong assumption | Frozen vectors are written by hand from section 4, and L00's `canonical_bytes` is the independent check |
| R4 | A driver silently returns floats after an upgrade | `test_numeric_is_always_fetched_as_text` runs against the real driver |
| R5 | `make check` already takes 10 to 14 minutes | L01 tests stay fast and separate; the full check still runs at every phase end |
| R6 | A later decision on erasure or retention changes the vault | No production bucket is locked until the bank decides |
| R7 | Work starts on a branch whose base is not merged | Rebase after PR #2 merges; L01 touches few L00 files |

## 9. Out of scope

The canonical model, matching, lineage graph, OCR, Cedar policies, posting, and any screen. No existing L00 service is rewritten. No cloud provider is chosen.
