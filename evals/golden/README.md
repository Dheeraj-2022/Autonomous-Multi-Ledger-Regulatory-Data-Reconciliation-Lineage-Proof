# evals/golden

Versioned golden sets of labelled breaks. Each version is a directory holding these files:

| File | What it is |
|---|---|
| `golden.jsonl` | One record per line, in RFC 8785 canonical form, sorted by `break_key`. |
| `golden.schema.json` | JSON Schema (Draft 2020-12), generated from `GoldenRecordV1`. A test fails on drift. |
| `source_run.json` | The dataset it was built from (`dataset_sha256`, configs, seed, rows), the builder settings and the rebuild command. |

## v1

- **Size.** 100 breaks covering all 12 sub-types, at least 8 each.
- **Source.** The seed-42, 100,000-row chaos dataset.
- **Contents.** 25 records have decoy documents, 9 have prompt-injection payloads, and 22
  convert a foreign amount at an FX snapshot (C-8). Together they cite 182 facts.
- **Labels.** The labelling rules, the action table and the known gaps are in
  [ADR-0005](../../docs/adr/0005-golden-set-v1-labeling.md).
- **Where labels come from.** Labels come from the generator's ground truth (`manifest/`),
  which the independent oracle confirmed exact. They never come from a reconciler.
- **Expected action.** Each record gets an action per sub-type, from
  `config/policy/golden_labeling.v1.yaml`.
- **Expected verdict (amendment A7, provisional).**
  - Default DENY.
  - READ and PROPOSE actions get ALLOW.
  - WRITE actions get ALLOW iff the INR amount is ≤ 4,162,500.00
    (`config/policy/materiality.v1.yaml`) and the category is not UNEXPLAINED_BREAK.
- **Verdict basis.** Every record carries its `verdict_basis`, so the verdict can be
  re-derived. `lp-golden validate` re-derives it.
- **No DENY in v1 (known gap).** Every v1 verdict is ALLOW. No break in the source dataset
  meets a DENY condition. See ADR-0005 before relying on the verdict field.

### Validate

```bash
uv run lp-golden validate evals/golden/v1/golden.jsonl
```

### Rebuild (byte-identical)

```bash
uv run lp-chaos generate --seed 42 --rows 100000 --force
uv run lp-golden build --dataset out/chaos/seed-42-rows-100000 --out evals/golden/v1
```

Citation `doc_id`s (`DOC-NNNNNNNN`) resolve to `evidence/<doc_id>.pdf|.eml` in the
regenerated dataset. Datasets are never committed. `make gate-L00` rebuilds v1 into a temp
directory and checks that it is byte-equal to the committed files, and that its
`dataset_sha256` matches `source_run.json`.
