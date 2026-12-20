import { useState, type JSX } from "react";
import { useApiResource } from "../api/context";
import type { FileIssue, FileSample, RunDetail, RunIntegrity, RunListItem } from "../api/types";
import { CREATE_DATASET_COMMAND } from "../config";
import { splitCsvLine } from "../lib/csv";
import { buildGenerateCommand, defaultGenerateForm, type GenerateField, type GenerateForm } from "../lib/generateCommand";
import { href } from "../lib/route";
import { SUBTYPES, humanize } from "../lib/taxonomy";
import { Callout, Command, CopyButton, EmptyState, Hash, Load, Md, PageHead, Panel, SourceFoot, Stat, StatusPill, SyntheticTag, count } from "../ui/components";
import { Icon } from "../ui/icons";

// ------------------------------------------------------------------ list

function RunState(props: { item: RunListItem }): JSX.Element {
  const s = props.item.state;
  return s === "complete" ? <StatusPill state="passed" label="Complete" /> : <StatusPill state="failed" label={s === "incomplete" ? "Incomplete" : "Malformed"} />;
}

export function RunsList(): JSX.Element {
  const res = useApiResource("runs", (c, s) => c.runs(s));
  return (
    <>
      <PageHead
        eyebrow="L00 · Dataset runs"
        title="Deterministic sandbox datasets"
        actions={
          <a className="btn primary" href={href(["runs", "compose"])}>
            <Icon name="terminal" size={14} /> Compose a generate command
          </a>
        }
      >
        <p>
          A run is one output of <code>lp-chaos generate</code>: the same seed, rows and config give the same bytes on every machine.
          These are test datasets for proving the oracle and building the golden set. They are not production reconciliations.
        </p>
      </PageHead>
      <Load resource={res} label="dataset runs">
        {(list, meta) => (
          <>
            {list.runs.length === 0 ? (
              <Panel>
                <EmptyState title="No dataset has been generated yet" icon="runs">
                  <p>
                    {list.chaos_root_present ? (
                      <>
                        <code>{list.chaos_root}</code> holds no runs.
                      </>
                    ) : (
                      <>
                        <code>{list.chaos_root}</code> does not exist.
                      </>
                    )}{" "}
                    Datasets are never committed. Generate the L00 dataset at the repository root:
                  </p>
                  <Command value={list.create_command} label="generate command" />
                </EmptyState>
              </Panel>
            ) : (
              <Panel title="Runs on this machine" sub={`Read from ${list.chaos_root}/ by the local API.`} flush>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th scope="col">Run</th>
                        <th scope="col">State</th>
                        <th scope="col" className="right">
                          Seed
                        </th>
                        <th scope="col" className="right">
                          Rows
                        </th>
                        <th scope="col">Evidence</th>
                        <th scope="col">Configs</th>
                        <th scope="col">dataset_sha256</th>
                        <th scope="col">Golden v1 source</th>
                      </tr>
                    </thead>
                    <tbody>
                      {list.runs.map((item) => {
                        const id = item.identity;
                        return (
                          <tr key={item.run_id}>
                            <td>
                              {item.state === "complete" ? (
                                <a href={href(["runs", item.run_id])}>
                                  <code>{item.run_id}</code>
                                </a>
                              ) : (
                                <code>{item.run_id}</code>
                              )}
                              <div className="row" style={{ marginTop: "4px" }}>
                                <SyntheticTag />
                              </div>
                            </td>
                            <td>
                              <RunState item={item} />
                              {item.problem !== null && <div className="small muted">{item.problem}</div>}
                            </td>
                            <td className="right num">{id === null ? "—" : id.seed}</td>
                            <td className="right num">{id === null ? "—" : count(id.rows)}</td>
                            <td>{id === null ? "—" : id.evidence ? "all" : "none"}</td>
                            <td className="small">
                              {id === null ? (
                                "—"
                              ) : (
                                <>
                                  <code>
                                    {id.configs.generator.id} v{id.configs.generator.version}
                                  </code>
                                  <br />
                                  <code>
                                    {id.configs.tolerances.id} v{id.configs.tolerances.version}
                                  </code>
                                </>
                              )}
                            </td>
                            <td>{id === null ? "—" : <Hash value={id.dataset_sha256} label="dataset_sha256" />}</td>
                            <td>{item.is_golden_source ? <StatusPill state="passed" label="Same dataset" /> : <span className="muted small">No</span>}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </Panel>
            )}
            <Callout tone="info" title="How verification is sourced">
              <p>
                The API never runs <code>lp-verify</code> and this page never claims a run was verified. A verifier result appears on a
                run only when <code>docs/STATUS.md</code> records one for that exact dataset directory, and it is quoted with its source
                and date.
              </p>
            </Callout>
            <SourceFoot meta={meta} />
          </>
        )}
      </Load>
    </>
  );
}

// ------------------------------------------------------------------ detail

const TABS = [
  ["identity", "Identity"],
  ["configs", "Configs"],
  ["files", "Files"],
  ["samples", "Samples"],
  ["manifest", "Manifest summary"],
  ["integrity", "Integrity"],
] as const;

function IdentityTab(props: { run: RunDetail }): JSX.Element {
  const r = props.run.record;
  const v = props.run.verifier;
  return (
    <div className="grid two">
      <Panel title="run.json" sub="Run record (run.v1): hashes, configs and the seed. It holds no labels, timestamps or host names.">
        <dl className="kv">
          <dt>schema_version</dt>
          <dd>
            <code>{r.schema_version}</code>
          </dd>
          <dt>generator</dt>
          <dd>
            <code>
              {r.generator.package} {r.generator.version}
            </code>
          </dd>
          <dt>seed / rows</dt>
          <dd className="num">
            {r.seed} / {count(r.rows)}
          </dd>
          <dt>evidence</dt>
          <dd>{String(r.evidence)}</dd>
          <dt>dataset_sha256</dt>
          <dd>
            <Hash value={r.dataset_sha256} label="dataset_sha256" full />
          </dd>
          <dt>evidence_sha256</dt>
          <dd>
            <Hash value={r.evidence_sha256} label="evidence_sha256" full />
            <div className="small muted">Stable per platform and lockfile only (PDF bytes depend on zlib).</div>
          </dd>
          <dt>output_sha256</dt>
          <dd>
            <Hash value={r.output_sha256} label="output_sha256" full />
          </dd>
          <dt>Golden v1 source</dt>
          <dd>
            {props.run.is_golden_source ? (
              <StatusPill state="passed" label="dataset_sha256 equals source_run.json" />
            ) : (
              <span className="small muted">
                Different dataset. Golden v1 was built from <Hash value={props.run.golden_source_dataset_sha256} label="golden source dataset_sha256" />
              </span>
            )}
          </dd>
        </dl>
      </Panel>
      <Panel title="Oracle verification (quoted, not run)" sub={props.run.verification_note}>
        {v === null ? (
          <EmptyState title="No recorded verifier result for this dataset">
            <p>
              <code>docs/STATUS.md</code> does not record an <code>lp-verify</code> result for <code>{props.run.dataset_dir}</code>. Run it
              yourself:
            </p>
            <Command value={`uv run lp-verify --dataset ${props.run.dataset_dir}`} label="verify command" />
          </EmptyState>
        ) : (
          <div className="stack">
            <blockquote className="prose" style={{ margin: 0 }}>
              <p className="row" style={{ gap: "8px" }}>
                <StatusPill state={v.step.state} /> <strong>Step {v.step.index}: {v.step.name}</strong>
              </p>
              <p>
                <Md text={v.step.result_text} />
              </p>
              <p className="small muted">
                Proof: <Md text={v.step.proof} />
              </p>
            </blockquote>
            <p className="small muted">
              Source: <code>{v.source}</code>
              {v.evidence_context !== null && <> ({v.evidence_context})</>}. {v.note}
            </p>
          </div>
        )}
      </Panel>
    </div>
  );
}

function ConfigsTab(props: { run: RunDetail }): JSX.Element {
  return (
    <div className="stack" style={{ gap: "20px" }}>
      {props.run.effective_configs.map((c) => (
        <Panel key={c.path} title={`${c.role} config`} sub={<code>{c.path}</code>}>
          <dl className="kv">
            <dt>sha256 (file in run/)</dt>
            <dd>
              <Hash value={c.sha256} label={`${c.role} config sha256`} />
            </dd>
            <dt>Recorded in run.json</dt>
            <dd>
              <Hash value={c.recorded_sha256} label={`${c.role} recorded sha256`} />{" "}
              {c.matches_run_record ? <StatusPill state="passed" label="Matches" /> : <StatusPill state="failed" label="Differs" />}
            </dd>
            <dt>Committed file</dt>
            <dd>
              <code>{c.committed_path}</code>{" "}
              {c.committed_sha256 === null ? (
                <span className="muted small">not found in the repository</span>
              ) : c.same_as_committed ? (
                <StatusPill state="passed" label="Same as committed" />
              ) : (
                <StatusPill state="not-run" label="Differs from committed" />
              )}
            </dd>
          </dl>
          <details className="disclosure" style={{ marginTop: "14px" }}>
            <summary>Show {c.path}</summary>
            <pre className="code" style={{ marginTop: "8px" }}>
              {c.text}
            </pre>
          </details>
        </Panel>
      ))}
    </div>
  );
}

function FilesTab(props: { run: RunDetail }): JSX.Element {
  return (
    <Panel title="Files" sub={`${count(props.run.files_total)} files hashed in run.json, by top-level directory.`}>
      <div className="row">
        {Object.entries(props.run.file_counts).map(([dir, n]) => (
          <span key={dir} className="tag">
            <code>{dir}/</code> {count(n)}
          </span>
        ))}
      </div>
      <p className="small muted" style={{ marginTop: "12px" }}>
        Per-file hashes are checked on the Integrity tab, which re-hashes every file on demand.
      </p>
    </Panel>
  );
}

function SampleTable(props: { name: string; sample: FileSample }): JSX.Element {
  const s = props.sample;
  const csv = s.file.toLowerCase().endsWith(".csv");
  const [head, ...rest] = s.lines;
  const header = csv && head !== undefined ? splitCsvLine(head) : [];
  const body = csv ? rest : s.lines;
  return (
    <Panel
      title={humanize(props.name)}
      sub={
        <>
          <code>{s.file}</code> · first {count(s.lines.length)} of {count(s.total_lines)} lines · {count(s.files_in_family)} file
          {s.files_in_family === 1 ? "" : "s"} in this family
        </>
      }
      flush
    >
      <div className="table-wrap">
        <table className="raw-table">
          {csv && (
            <thead>
              <tr>
                {header.map((h, i) => (
                  <th key={i} scope="col">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
          )}
          <tbody>
            {body.map((line, i) => (
              <tr key={i}>
                {csv ? splitCsvLine(line).map((c, j) => <td key={j}>{c}</td>) : <td>{line}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function SamplesTab(props: { runId: string }): JSX.Element {
  const res = useApiResource(`samples:${props.runId}`, (c, s) => c.samples(props.runId, { lines: 12 }, s));
  return (
    <Load resource={res} label="file samples">
      {(samples, meta) => (
        <div className="stack" style={{ gap: "20px" }}>
          <Callout tone="danger" title="Untrusted raw text">
            <p>
              The first lines of each file, exactly as stored. Cells and lines are shown as plain text: nothing in them is interpreted,
              followed or executed.
            </p>
          </Callout>
          <h2>Ledgers</h2>
          {Object.entries(samples.ledgers).map(([name, s]) => (
            <SampleTable key={name} name={name} sample={s} />
          ))}
          <h2>Reference data</h2>
          {Object.entries(samples.reference).map(([name, s]) => (
            <SampleTable key={name} name={name} sample={s} />
          ))}
          <SourceFoot meta={meta} />
        </div>
      )}
    </Load>
  );
}

function ManifestTab(props: { run: RunDetail }): JSX.Element {
  const s = props.run.summary;
  return (
    <div className="stack" style={{ gap: "20px" }}>
      <Callout tone="warn" title="Ground truth for testing, never a reconciliation input">
        <p>
          The manifest records what the generator injected. Only test tooling reads it: <code>lp-verify</code> grades the oracle against
          it, and the golden builder takes labels from it. Reconcilers never read it.
        </p>
      </Callout>
      <div className="stats">
        <Stat label="Break events" value={count(s.break_events)} note={`event rate ${s.event_rate}`} />
        <Stat label="Gateway rows" value={count(s.gateway_rows)} />
        <Stat label="Rows touched" value={count(s.gateway_rows_touched)} note={`rate ${s.rows_touched_rate}`} />
        <Stat label="Batches broken" value={`${count(s.batches_broken)} / ${count(s.batches_total)}`} note={`fraction ${s.broken_batch_fraction}`} />
      </div>
      <Panel title="Breaks per sub-type" sub="All 12 sub-types are listed, including any with zero rows." flush>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Sub-type</th>
                <th scope="col">Category</th>
                <th scope="col">Key kind</th>
                <th scope="col" className="right">
                  Breaks
                </th>
                <th scope="col">
                  <span className="visually-hidden">Explore</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {SUBTYPES.map((t) => (
                <tr key={t.id}>
                  <td>
                    <code>{t.id}</code>
                  </td>
                  <td>{humanize(t.category)}</td>
                  <td>
                    <code>{t.keyKind}</code>
                  </td>
                  <td className="right num">{count(s.per_subtype[t.id] ?? 0)}</td>
                  <td>
                    <a href={href(["breaks"], { run: props.run.run_id, subtype: t.id })}>Explore</a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}

function IssueList(props: { title: string; items: readonly FileIssue[]; total: number; cap: number }): JSX.Element | null {
  if (props.total === 0) return null;
  return (
    <Panel title={`${props.title} (${count(props.total)})`} sub={props.total > props.cap ? `First ${String(props.cap)} shown.` : undefined} flush>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Path</th>
              <th scope="col">Stored sha256 (run.json)</th>
              <th scope="col">Computed sha256 (now)</th>
            </tr>
          </thead>
          <tbody>
            {props.items.map((i) => (
              <tr key={i.path}>
                <td>
                  <code>{i.path}</code>
                </td>
                <td>{i.stored === null ? <span className="muted">—</span> : <Hash value={i.stored} label={`stored sha256 of ${i.path}`} />}</td>
                <td>{i.computed === null ? <span className="muted">—</span> : <Hash value={i.computed} label={`computed sha256 of ${i.path}`} />}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function IntegrityReport(props: { report: RunIntegrity }): JSX.Element {
  const r = props.report;
  return (
    <div className="stack" style={{ gap: "20px" }}>
      <Callout tone={r.intact ? "info" : "danger"} title={r.intact ? "Files intact" : "Files do not match run.json"} role="status">
        <p className="row" style={{ gap: "8px" }}>
          {r.intact ? <StatusPill state="passed" label="Intact" /> : <StatusPill state="failed" label="Not intact" />}
          <span>
            {count(r.files_matching)} of {count(r.files_recorded)} recorded files match · {count(r.files_present)} present · {count(r.elapsed_ms)} ms
          </span>
        </p>
      </Callout>
      <Panel title="Tree hashes" sub="Computed now with the run.v1 recipe, and stored in run.json. The two columns are kept apart on purpose." flush>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Hash</th>
                <th scope="col">Computed (now)</th>
                <th scope="col">Stored (run.json)</th>
                <th scope="col">Result</th>
              </tr>
            </thead>
            <tbody>
              {r.tree_hashes.map((h) => (
                <tr key={h.name}>
                  <th scope="row">
                    <code>{h.name}</code>
                  </th>
                  <td>
                    <Hash value={h.computed} label={`computed ${h.name}`} />
                  </td>
                  <td>
                    <Hash value={h.stored} label={`stored ${h.name}`} />
                  </td>
                  <td>{h.matches ? <StatusPill state="passed" label="Equal" /> : <StatusPill state="failed" label="Different" />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      <IssueList title="Mismatched files" items={r.mismatched} total={r.mismatched_total} cap={r.list_cap} />
      <IssueList title="Missing files" items={r.missing} total={r.missing_total} cap={r.list_cap} />
      <IssueList title="Extra files" items={r.extra} total={r.extra_total} cap={r.list_cap} />
      {r.links_total > 0 && (
        <Panel title={`Links refused (${count(r.links_total)})`}>
          <ul>
            {r.links.map((l) => (
              <li key={l}>
                <code>{l}</code>
              </li>
            ))}
          </ul>
        </Panel>
      )}
    </div>
  );
}

function IntegrityResult(props: { runId: string; attempt: number }): JSX.Element {
  const res = useApiResource(`integrity:${props.runId}:${String(props.attempt)}`, (c, s) => c.integrity(props.runId, s));
  return (
    <Load resource={res} label="integrity check">
      {(report, meta) => (
        <>
          <IntegrityReport report={report} />
          <SourceFoot meta={meta} />
        </>
      )}
    </Load>
  );
}

function IntegrityTab(props: { runId: string }): JSX.Element {
  const [attempt, setAttempt] = useState(0);
  return (
    <div className="stack" style={{ gap: "20px" }}>
      <Callout tone="warn" title="File integrity only" role="note">
        <p>
          This re-hashes every file the run records and recomputes its tree hashes. It does <strong>not</strong> rerun{" "}
          <code>lp-verify</code> and does not prove reconciliation correctness.
        </p>
      </Callout>
      <div className="row">
        <button
          type="button"
          className="btn primary"
          onClick={() => {
            setAttempt((n) => n + 1);
          }}
        >
          {attempt === 0 ? "Run integrity check" : "Run it again"}
        </button>
        <span className="small muted">
          Reads every file of the run. On the 100K-row dataset this took about 2 s with a warm disk cache and about 30 s cold.
        </span>
      </div>
      {attempt > 0 && <IntegrityResult runId={props.runId} attempt={attempt} />}
    </div>
  );
}

export function RunDetailView(props: { runId: string; tab: string }): JSX.Element {
  const res = useApiResource(`run:${props.runId}`, (c, s) => c.run(props.runId, s));
  const known = TABS.some(([k]) => k === props.tab);
  return (
    <>
      <PageHead eyebrow="L00 · Dataset run" title={props.runId} actions={<SyntheticTag label="Synthetic dataset" />} />
      <nav className="tabs" aria-label="Run sections">
        {TABS.map(([key, label]) => (
          <a key={key} href={href(["runs", props.runId, key])} aria-current={props.tab === key ? "page" : undefined}>
            {label}
          </a>
        ))}
      </nav>
      <Load resource={res} label="run detail">
        {(run, meta) => (
          <>
            {props.tab === "identity" && <IdentityTab run={run} />}
            {props.tab === "configs" && <ConfigsTab run={run} />}
            {props.tab === "files" && <FilesTab run={run} />}
            {props.tab === "samples" && <SamplesTab runId={run.run_id} />}
            {props.tab === "manifest" && <ManifestTab run={run} />}
            {props.tab === "integrity" && <IntegrityTab runId={run.run_id} />}
            {!known && (
              <Panel>
                <EmptyState title="Unknown section" />
              </Panel>
            )}
            <SourceFoot meta={meta} />
          </>
        )}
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
    <div className="field">
      <label htmlFor={id}>{props.label}</label>
      <input
        id={id}
        type="text"
        spellCheck={false}
        autoComplete="off"
        value={props.form[props.field]}
        placeholder={props.placeholder}
        aria-invalid={props.error === undefined ? "false" : "true"}
        aria-describedby={`${id}-hint${props.error === undefined ? "" : ` ${id}-error`}`}
        onChange={(e) => {
          props.onInput(props.field, e.currentTarget.value);
        }}
      />
      <span className="hint" id={`${id}-hint`}>
        {props.hint}
      </span>
      {props.error !== undefined && (
        <span className="error" id={`${id}-error`}>
          {props.error}
        </span>
      )}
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
          Build an <code>lp-chaos generate</code> command from the options the real CLI accepts, then run it in a terminal at the
          repository root. The workbench and its API are read-only: they cannot start runs.
        </p>
      </PageHead>
      <Callout tone="warn" title="Nothing runs from this page" role="note">
        <p>This form only assembles text. No dataset is created and no run is recorded. The CLI's own validation is authoritative.</p>
        <p>
          The L00 dataset every screen expects: <code>{CREATE_DATASET_COMMAND}</code>
        </p>
      </Callout>
      <div className="grid wide-left">
        <Panel title="Options" sub="Mirrors chaos_generator/cli.py.">
          <form
            className="stack"
            style={{ gap: "16px" }}
            onSubmit={(e) => {
              e.preventDefault();
            }}
            noValidate
          >
            <div className="grid two" style={{ gap: "16px" }}>
              <TextField {...fieldProps} field="seed" label="--seed (required)" hint="Integer ≥ 0. Same seed, same bytes." error={cmd.errors.seed} />
              <TextField {...fieldProps} field="rows" label="--rows" hint="Gateway rows, integer ≥ 1. Default 100000." error={cmd.errors.rows} />
              <TextField {...fieldProps} field="injectionRate" label="--injection-rate" placeholder="config: 0.005" hint="Optional decimal fraction within 0..1." error={cmd.errors.injectionRate} />
              <TextField {...fieldProps} field="minPerSubtype" label="--min-per-subtype" placeholder="config: 6" hint="Optional integer ≥ 1." error={cmd.errors.minPerSubtype} />
              <TextField {...fieldProps} field="workers" label="--workers" placeholder="min(8, CPU count)" hint="Optional integer ≥ 1. Changes no output byte." error={cmd.errors.workers} />
              <TextField {...fieldProps} field="config" label="--config" hint="Generator config YAML (generator.v1 schema)." error={cmd.errors.config} />
            </div>
            <TextField {...fieldProps} field="out" label="--out" placeholder={cmd.outDir} hint="Optional. Default out/chaos/seed-<seed>-rows-<rows>." error={undefined} />
            <fieldset className="field" style={{ border: 0, padding: 0, margin: 0 }}>
              <legend className="label">--evidence</legend>
              <div className="segmented">
                {(["all", "none"] as const).map((v) => (
                  <label key={v}>
                    <input
                      type="radio"
                      name="evidence"
                      value={v}
                      checked={form.evidence === v}
                      onChange={() => {
                        setForm((f) => ({ ...f, evidence: v }));
                      }}
                    />
                    {v === "all" ? "all (render PDFs + e-mails)" : "none"}
                  </label>
                ))}
              </div>
            </fieldset>
            <label className="check">
              <input
                type="checkbox"
                checked={form.force}
                onChange={(e) => {
                  const checked = e.currentTarget.checked;
                  setForm((f) => ({ ...f, force: checked }));
                }}
              />
              --force: replace an earlier dataset in the output directory (never deletes a directory the tool did not write)
            </label>
          </form>
        </Panel>
        <div className="stack" style={{ gap: "20px", alignContent: "start" }}>
          <Panel title="Command">
            {valid ? (
              <div className="stack">
                <div className="cmd">
                  <code>{cmd.display}</code>
                  <CopyButton value={cmd.display} label="generate command" />
                </div>
                <p className="small muted">
                  Writes to <code>{cmd.outDir}</code>. Then grade the oracle against its manifest:
                </p>
                <Command value={`uv run lp-verify --dataset ${cmd.outDir}`} label="verify command" />
                {large && (
                  <Callout tone="warn" title="Large runs are not demonstrated locally">
                    <p>Runs above 100,000 rows have not been proven on this machine. The 1M-row memory test has not been run (STATUS.md, known gap 2).</p>
                  </Callout>
                )}
              </div>
            ) : (
              <p className="muted" role="status">
                Fix the highlighted fields to see the command.
              </p>
            )}
          </Panel>
          <Panel title="After a run">
            <p className="small">
              The API reads <code>out/chaos/</code> on every request, so a new run appears on the <a href={href(["runs"])}>runs page</a>{" "}
              as soon as it is written. No refresh step is needed.
            </p>
          </Panel>
        </div>
      </div>
    </>
  );
}
