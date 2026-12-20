import type { JSX } from "preact";
import { useState } from "preact/hooks";
import { data } from "../data";
import type { DocumentsFixture, FileSample, RunFixture, StatusFixture } from "../data/types";
import { countBy } from "../lib/breaks";
import { splitCsvLine } from "../lib/csv";
import { buildGenerateCommand, defaultGenerateForm, type GenerateField, type GenerateForm } from "../lib/generateCommand";
import { href } from "../lib/route";
import { SUBTYPES, humanize } from "../lib/taxonomy";
import {
  Callout, CopyButton, EmptyState, Hash, Load, Md, NoSnapshot, PageHead, Panel, SourceFoot, Stat, StatusPill, SyntheticTag, count,
} from "../ui/components";
import { Icon } from "../ui/icons";
import { all, useResource } from "../ui/resource";

const RUN_ID = "seed-42-rows-100000";

function stepNamed(status: StatusFixture, name: string): StatusFixture["steps"][number] | undefined {
  return status.steps.find((s) => s.name === name);
}

// ------------------------------------------------------------------ list

export function RunsList(): JSX.Element {
  const res = all(useResource(() => data.run(), "run"), useResource(() => data.status(), "status"));
  return (
    <>
      <PageHead
        eyebrow="L00 · Dataset runs"
        title="Deterministic sandbox datasets"
        actions={<a class="btn primary" href={href(["runs", "compose"])}><Icon name="terminal" size={14} /> Compose a generate command</a>}
      >
        <p>
          A run is one output of <code>lp-chaos generate</code>: the same seed, rows and config give the same bytes on every
          machine. These are test datasets for proving the oracle and building the golden set. They are not production
          reconciliations.
        </p>
      </PageHead>
      <Load resource={res} label="dataset runs">
        {([run, status]) => {
          if (run === null) return <Panel><NoSnapshot /></Panel>;
          const r = run.run;
          const verify = stepNamed(status, "verify");
          const determinism = stepNamed(status, "determinism");
          return (
            <>
              <Panel title="Datasets in this workbench" sub="One snapshot is bundled: the seed-42 dataset that golden v1 was built from." flush>
                <div class="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th scope="col">Dataset</th>
                        <th scope="col" class="right">Seed</th>
                        <th scope="col" class="right">Rows</th>
                        <th scope="col">Evidence</th>
                        <th scope="col">Configs</th>
                        <th scope="col">dataset_sha256</th>
                        <th scope="col">Oracle verification</th>
                        <th scope="col">100K determinism</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr>
                        <td>
                          <a href={href(["runs", RUN_ID])}><code>{run.dataset_dir}</code></a>
                          <div class="row" style={{ marginTop: "4px" }}><SyntheticTag /></div>
                        </td>
                        <td class="right num">{r.seed}</td>
                        <td class="right num">{count(r.rows)}</td>
                        <td>{r.evidence ? "all" : "none"}</td>
                        <td class="small">
                          <code>{r.configs.generator.id} v{r.configs.generator.version}</code><br />
                          <code>{r.configs.tolerances.id} v{r.configs.tolerances.version}</code>
                        </td>
                        <td><Hash value={r.dataset_sha256} label="dataset_sha256" /></td>
                        <td>{verify === undefined ? "—" : <><StatusPill state={verify.state} /><div class="small muted"><Md text={verify.result} /></div></>}</td>
                        <td>{determinism === undefined ? "—" : <><StatusPill state={determinism.state} /><div class="small muted">Tested at 2,500 and 5,000 rows only</div></>}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </Panel>
              <Callout tone="info" title="How verification states are sourced">
                <p>
                  Verification and determinism states come from <code>docs/STATUS.md</code> (gate steps 4 and 5). The workbench
                  does not run <code>lp-verify</code> or compare tree hashes itself.
                </p>
              </Callout>
              <SourceFoot provenance={run.provenance} />
            </>
          );
        }}
      </Load>
    </>
  );
}

// ------------------------------------------------------------------ detail

const TABS = [
  ["metadata", "Run metadata"],
  ["ledgers", "Ledgers"],
  ["reference", "Reference data"],
  ["manifest", "Manifest summary"],
  ["evidence", "Evidence"],
] as const;

function SampleTable(props: { sample: FileSample; title: string; note?: string }): JSX.Element {
  const s = props.sample;
  const csv = s.header !== "";
  const header = csv ? splitCsvLine(s.header) : [];
  return (
    <Panel title={props.title} sub={<><code>{s.file}</code> · showing {count(s.rows.length)} of {count(s.total_rows)} {csv ? "rows" : "lines"}{props.note === undefined ? "" : ` · ${props.note}`}</>} flush>
      <div class="table-wrap">
        <table class="raw-table">
          {csv && (
            <thead>
              <tr>{header.map((h) => <th key={h} scope="col">{h}</th>)}</tr>
            </thead>
          )}
          <tbody>
            {s.rows.map((line, i) => (
              <tr key={i}>{csv ? splitCsvLine(line).map((c, j) => <td key={j}>{c}</td>) : <td>{line}</td>}</tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function MetadataTab(props: { run: RunFixture }): JSX.Element {
  const r = props.run.run;
  return (
    <div class="stack" style={{ gap: "20px" }}>
      <div class="grid two">
        <Panel title="run.json" sub="Run record (run.v1): hashes, configs and the seed. It holds no labels, timestamps or host names.">
          <dl class="kv">
            <dt>schema_version</dt><dd><code>{r.schema_version}</code></dd>
            <dt>generator</dt><dd><code>{r.generator.package} {r.generator.version}</code></dd>
            <dt>seed / rows</dt><dd class="num">{r.seed} / {count(r.rows)}</dd>
            <dt>evidence</dt><dd>{String(r.evidence)}</dd>
            <dt>dataset_sha256</dt><dd><Hash value={r.dataset_sha256} label="dataset_sha256" full /></dd>
            <dt>evidence_sha256</dt><dd><Hash value={r.evidence_sha256} label="evidence_sha256" full /><div class="small muted">Stable per platform and lockfile only (PDF bytes depend on zlib).</div></dd>
            <dt>output_sha256</dt><dd><Hash value={r.output_sha256} label="output_sha256" full /></dd>
          </dl>
        </Panel>
        <Panel title="Effective configs" sub="Recorded in run/ and fingerprinted in run.json.">
          <dl class="kv">
            <dt><code>{r.configs.generator.id}</code></dt>
            <dd>v{r.configs.generator.version} · <Hash value={r.configs.generator.sha256} label="generator config sha256" /></dd>
            <dt><code>{r.configs.tolerances.id}</code></dt>
            <dd>v{r.configs.tolerances.version} · <Hash value={r.configs.tolerances.sha256} label="tolerances sha256" /></dd>
          </dl>
          <details class="disclosure" style={{ marginTop: "14px" }}>
            <summary>Show run/generator.config.yaml</summary>
            <pre class="code" style={{ marginTop: "8px" }}>{props.run.effective_configs.generator}</pre>
          </details>
          <details class="disclosure" style={{ marginTop: "10px" }}>
            <summary>Show run/tolerances.config.yaml</summary>
            <pre class="code" style={{ marginTop: "8px" }}>{props.run.effective_configs.tolerances}</pre>
          </details>
        </Panel>
      </div>
      <Panel title="Files" sub={`${count(props.run.files_total)} files hashed in run.json. Evidence files are counted, not listed.`} flush>
        <div class="row" style={{ padding: "0 20px 12px" }}>
          {Object.entries(props.run.file_counts).map(([dir, n]) => <span key={dir} class="tag"><code>{dir}/</code> {count(n)}</span>)}
        </div>
        <div class="table-wrap" style={{ maxHeight: "420px" }}>
          <table>
            <thead><tr><th scope="col">Path</th><th scope="col">sha256</th></tr></thead>
            <tbody>
              {Object.entries(props.run.files).map(([path, sha]) => (
                <tr key={path}><td><code>{path}</code></td><td><Hash value={sha} label={`sha256 of ${path}`} /></td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}

function LedgersTab(props: { run: RunFixture }): JSX.Element {
  const l = props.run.ledgers;
  const show = (key: string, title: string, note?: string): JSX.Element | null => {
    const s = l[key];
    return s === undefined ? null : <SampleTable sample={s} title={title} {...(note === undefined ? {} : { note })} />;
  };
  return (
    <div class="stack" style={{ gap: "20px" }}>
      <Callout tone="info" title="Three ledgers, one money trail">
        <p>
          A gateway transaction (<code>GTX…</code>) settles in a batch (<code>SB…</code>). The bank credits each batch once, with
          the batch id in its reference. The ERP posts one <code>GATEWAY_TXN</code> journal per transaction and one
          <code> SETTLEMENT</code> journal per credited batch. Amounts are exact decimals (ledger-files.v1).
        </p>
      </Callout>
      {show("gateway", "Gateway transactions (CSV)", "one file per calendar day")}
      {show("bank_a_mt940", "Bank A statement (MT940)", "comma decimal separator, CRLF")}
      {show("bank_b_csv", "Bank B statement (CSV)")}
      {show("erp_gl", "ERP general ledger journal lines (CSV)")}
    </div>
  );
}

function ReferenceTab(props: { run: RunFixture }): JSX.Element {
  const titles: Record<string, string> = {
    merchants: "Merchants",
    bank_accounts: "Bank accounts",
    chart_of_accounts: "Chart of accounts",
    rate_cards: "Contracted MDR rate cards",
    fx_snapshots: "FX snapshots (INR per unit, 6 dp)",
    business_calendar: "Business calendar",
  };
  return (
    <div class="stack" style={{ gap: "20px" }}>
      {Object.entries(props.run.reference).map(([key, sample]) => (
        <SampleTable key={key} sample={sample} title={titles[key] ?? key} />
      ))}
    </div>
  );
}

function ManifestTab(props: { run: RunFixture }): JSX.Element {
  const s = props.run.summary;
  return (
    <div class="stack" style={{ gap: "20px" }}>
      <Callout tone="warn" title="Ground truth for testing, never a reconciliation input">
        <p>
          The manifest records what the generator injected. Only test tooling reads it: <code>lp-verify</code> grades the oracle
          against it, and the golden builder takes labels from it. Reconcilers never read it (amendment A9).
        </p>
      </Callout>
      <div class="stats">
        <Stat label="Break events" value={count(s.break_events)} note={`event rate ${s.event_rate}`} />
        <Stat label="Gateway rows" value={count(s.gateway_rows)} />
        <Stat label="Rows touched" value={count(s.gateway_rows_touched)} note={`rate ${s.rows_touched_rate}`} />
        <Stat label="Batches broken" value={`${count(s.batches_broken)} / ${count(s.batches_total)}`} note={`fraction ${s.broken_batch_fraction}`} />
      </div>
      <Panel title="Breaks per sub-type" sub="All 12 sub-types are listed, including any with zero rows." flush>
        <div class="table-wrap">
          <table>
            <thead><tr><th scope="col">Sub-type</th><th scope="col">Category</th><th scope="col">Key kind</th><th scope="col" class="right">Breaks</th><th scope="col"><span class="visually-hidden">Explore</span></th></tr></thead>
            <tbody>
              {SUBTYPES.map((t) => (
                <tr key={t.id}>
                  <td><code>{t.id}</code></td>
                  <td>{humanize(t.category)}</td>
                  <td><code>{t.keyKind}</code></td>
                  <td class="right num">{count(s.per_subtype[t.id] ?? 0)}</td>
                  <td><a href={href(["breaks"], { subtype: t.id })}>Explore</a></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}

function EvidenceTab(props: { run: RunFixture; docs: DocumentsFixture | null }): JSX.Element {
  const evidenceFiles = props.run.file_counts["evidence"] ?? 0;
  if (props.docs === null) return <Panel><NoSnapshot /></Panel>;
  const formats = countBy(props.docs.documents, (d) => d.format);
  const decoys = props.docs.documents.filter((d) => d.is_decoy).length;
  const injected = props.docs.documents.filter((d) => d.has_prompt_injection).length;
  return (
    <div class="stack" style={{ gap: "20px" }}>
      <Callout tone="synthetic" title="Synthetic, untrusted documents">
        <p>
          Every break gets a primary document and an e-mail thread. Some documents are decoys and some carry prompt-injection
          payloads for the L09 red-team suite. Reconcilers never read these documents; investigators will.
        </p>
      </Callout>
      <div class="stats">
        <Stat label="Documents in dataset" value={count(props.docs.documents_in_dataset)} note={`${count(evidenceFiles)} files under evidence/`} />
        <Stat label="In this snapshot" value={count(props.docs.documents.length)} note="filed with the 100 golden breaks" />
        <Stat label="Decoys (snapshot)" value={count(decoys)} />
        <Stat label="With injection payload" value={count(injected)} />
      </div>
      <Panel title="Snapshot by format">
        <dl class="kv">
          <dt>Text PDF</dt><dd class="num">{count(formats.get("pdf_text") ?? 0)}</dd>
          <dt>Scanned PDF</dt><dd class="num">{count(formats.get("pdf_scanned") ?? 0)} <span class="muted small">(image only, no text layer)</span></dd>
          <dt>E-mail (.eml)</dt><dd class="num">{count(formats.get("eml") ?? 0)}</dd>
        </dl>
        <p style={{ marginTop: "14px" }}><a class="btn" href={href(["evidence"])}>Open the evidence inspector <Icon name="arrow" size={14} /></a></p>
      </Panel>
    </div>
  );
}

export function RunDetail(props: { id: string; tab: string }): JSX.Element {
  const res = all(useResource(() => data.run(), "run"), useResource(() => data.documents(), "documents"));
  if (props.id !== RUN_ID) {
    return (
      <>
        <PageHead eyebrow="L00 · Dataset runs" title={props.id} />
        <Panel>
          <EmptyState title="No snapshot of this dataset">
            <p>Only <code>{RUN_ID}</code> is bundled. Generate other datasets locally with <a href={href(["runs", "compose"])}>a composed command</a>.</p>
          </EmptyState>
        </Panel>
      </>
    );
  }
  return (
    <>
      <PageHead eyebrow="L00 · Dataset run" title={RUN_ID} actions={<SyntheticTag label="Synthetic dataset" />}>
        <p>Seed 42, 100,000 gateway rows, evidence rendered. The source dataset of golden set v1.</p>
      </PageHead>
      <nav class="tabs" aria-label="Run sections">
        {TABS.map(([key, label]) => (
          <a key={key} href={href(["runs", RUN_ID, key])} aria-current={props.tab === key ? "page" : undefined}>{label}</a>
        ))}
      </nav>
      <Load resource={res} label="run detail">
        {([run, docs]) => {
          if (run === null) return <Panel><NoSnapshot /></Panel>;
          return (
            <>
              {props.tab === "metadata" && <MetadataTab run={run} />}
              {props.tab === "ledgers" && <LedgersTab run={run} />}
              {props.tab === "reference" && <ReferenceTab run={run} />}
              {props.tab === "manifest" && <ManifestTab run={run} />}
              {props.tab === "evidence" && <EvidenceTab run={run} docs={docs} />}
              {!TABS.some(([k]) => k === props.tab) && <Panel><EmptyState title="Unknown section" /></Panel>}
              <SourceFoot provenance={run.provenance} />
            </>
          );
        }}
      </Load>
    </>
  );
}

// ------------------------------------------------------------------ compose

function TextField(props: {
  form: GenerateForm;
  field: GenerateField;
  label: string;
  hint: string;
  error: string | undefined;
  placeholder?: string;
  onInput: (field: GenerateField, value: string) => void;
}): JSX.Element {
  const id = `gen-${props.field}`;
  return (
    <div class="field">
      <label for={id}>{props.label}</label>
      <input
        id={id}
        type="text"
        spellcheck={false}
        autocomplete="off"
        value={props.form[props.field]}
        placeholder={props.placeholder}
        aria-invalid={props.error === undefined ? "false" : "true"}
        aria-describedby={`${id}-hint${props.error === undefined ? "" : ` ${id}-error`}`}
        onInput={(e) => { props.onInput(props.field, e.currentTarget.value); }}
      />
      <span class="hint" id={`${id}-hint`}>{props.hint}</span>
      {props.error !== undefined && <span class="error" id={`${id}-error`}>{props.error}</span>}
    </div>
  );
}

export function ComposeRun(): JSX.Element {
  const [form, setForm] = useState<GenerateForm>(defaultGenerateForm);
  const cmd = buildGenerateCommand(form);
  const set = (field: GenerateField, value: string): void => {
    setForm((f) => ({ ...f, [field]: value }));
  };
  const valid = Object.keys(cmd.errors).length === 0;
  const large = valid && BigInt(form.rows.trim()) > 100000n;
  const fieldProps = { form, onInput: set };
  return (
    <>
      <PageHead eyebrow="L00 · Dataset runs" title="Compose a generate command">
        <p>
          Build an <code>lp-chaos generate</code> command from the options the real CLI accepts, then run it in a terminal at
          the repository root. The workbench cannot start runs: L00 has no API.
        </p>
      </PageHead>
      <Callout tone="warn" title="Nothing runs from this page" role="note">
        <p>
          This form only assembles text. No dataset is created and no run is recorded. The CLI's own validation is authoritative.
        </p>
      </Callout>
      <div class="grid wide-left">
        <Panel title="Options" sub="Mirrors chaos_generator/cli.py.">
          <form class="stack" style={{ gap: "16px" }} onSubmit={(e) => { e.preventDefault(); }} noValidate>
            <div class="grid two" style={{ gap: "16px" }}>
              <TextField {...fieldProps} field="seed" label="--seed (required)" hint="Integer ≥ 0. Same seed, same bytes." error={cmd.errors.seed} />
              <TextField {...fieldProps} field="rows" label="--rows" hint="Gateway rows, integer ≥ 1. Default 100000." error={cmd.errors.rows} />
              <TextField {...fieldProps} field="injectionRate" label="--injection-rate" placeholder="config: 0.005" hint="Optional decimal fraction within 0..1." error={cmd.errors.injectionRate} />
              <TextField {...fieldProps} field="minPerSubtype" label="--min-per-subtype" placeholder="config: 6" hint="Optional integer ≥ 1." error={cmd.errors.minPerSubtype} />
              <TextField {...fieldProps} field="workers" label="--workers" placeholder="min(8, CPU count)" hint="Optional integer ≥ 1. Changes no output byte." error={cmd.errors.workers} />
              <TextField {...fieldProps} field="config" label="--config" hint="Generator config YAML (generator.v1 schema)." error={cmd.errors.config} />
            </div>
            <TextField {...fieldProps} field="out" label="--out" placeholder={cmd.outDir} hint="Optional. Default out/chaos/seed-<seed>-rows-<rows>." error={undefined} />
            <fieldset class="field" style={{ border: 0, padding: 0, margin: 0 }}>
              <legend class="label">--evidence</legend>
              <div class="segmented">
                {(["all", "none"] as const).map((v) => (
                  <label key={v}>
                    <input type="radio" name="evidence" value={v} checked={form.evidence === v} onChange={() => { setForm((f) => ({ ...f, evidence: v })); }} />
                    {v === "all" ? "all (render PDFs + e-mails)" : "none"}
                  </label>
                ))}
              </div>
            </fieldset>
            <label class="check">
              <input type="checkbox" checked={form.force} onChange={(e) => { const checked = e.currentTarget.checked; setForm((f) => ({ ...f, force: checked })); }} />
              --force: replace an earlier dataset in the output directory (never deletes a directory the tool did not write)
            </label>
          </form>
        </Panel>
        <div class="stack" style={{ gap: "20px", alignContent: "start" }}>
          <Panel title="Command">
            {valid ? (
              <div class="stack">
                <div class="cmd">
                  <code>{cmd.display}</code>
                  <CopyButton value={cmd.display} label="generate command" />
                </div>
                <p class="small muted">Writes to <code>{cmd.outDir}</code>. Then grade the oracle against its manifest:</p>
                <div class="cmd">
                  <code>{`uv run lp-verify --dataset ${cmd.outDir}`}</code>
                  <CopyButton value={`uv run lp-verify --dataset ${cmd.outDir}`} label="verify command" />
                </div>
                {large && (
                  <Callout tone="warn" title="Large runs are not demonstrated locally">
                    <p>Runs above 100,000 rows have not been proven on this machine. The 1M-row memory test has not been run (STATUS.md, known gap 2).</p>
                  </Callout>
                )}
              </div>
            ) : (
              <p class="muted" role="status">Fix the highlighted fields to see the command.</p>
            )}
          </Panel>
          <Panel title="After a run">
            <div class="prose small">
              <p>The workbench shows only the bundled seed-42 snapshot. To refresh it after regenerating that dataset:</p>
              <div class="cmd"><code>uv run --frozen python apps/workbench/scripts/extract_fixtures.py</code></div>
            </div>
          </Panel>
        </div>
      </div>
    </>
  );
}
