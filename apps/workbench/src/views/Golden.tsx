import type { JSX } from "react";
import { useApiResource } from "../api/context";
import type { GoldenRecord, GoldenRow, GoldenSummary, RunList } from "../api/types";
import { all } from "../api/useResource";
import { href, withQuery, type Route } from "../lib/route";
import { CATEGORIES, SUBTYPES, subtypesOf } from "../lib/taxonomy";
import {
  Amount,
  BarList,
  Callout,
  CategoryTag,
  Command,
  EmptyState,
  Hash,
  Load,
  PageHead,
  Pager,
  Panel,
  ProvisionalBadge,
  SourceFoot,
  Stat,
  StatusPill,
  count,
  navigate,
} from "../ui/components";
import { Icon } from "../ui/icons";

const PAGE_SIZE = 25;

function ProvisionalNotice(): JSX.Element {
  return (
    <Callout tone="pending" title="Verdicts are provisional-L00 labels, not Cedar decisions" role="note">
      <p>
        Each expected verdict comes from written rule A7 (ADR-0005, <code>config/policy/golden_labeling.v1.yaml</code>) applied to
        generator ground truth. No policy engine exists in L00. When the Cedar policy service is built, its decisions must reproduce
        these labels.
      </p>
    </Callout>
  );
}

function Verdict(props: { verdict: "ALLOW" | "DENY" }): JSX.Element {
  return (
    <span className="row" style={{ gap: "6px", flexWrap: "nowrap" }}>
      <span className="tag">{props.verdict}</span>
      <ProvisionalBadge />
      <span className="small muted">not a Cedar decision</span>
    </span>
  );
}

/** The local run golden v1 was built from, if this machine has it (citations link into it). */
function sourceRunId(runs: RunList): string | undefined {
  return runs.runs.find((r) => r.state === "complete" && r.is_golden_source)?.run_id;
}

function ValidationPanel(props: { g: GoldenSummary }): JSX.Element {
  const v = props.g.validation;
  const c = props.g.coverage;
  return (
    <Panel title="Validation" sub="Checked live by the API against the committed JSON Schema and the pydantic model, each time this page loads.">
      <div className="stack" style={{ gap: "16px" }}>
        <p className="row" style={{ gap: "8px" }}>
          {v.schema_valid && v.errors.length === 0 ? (
            <StatusPill state="passed" label={`Schema-valid (${v.schema_title ?? "schema"})`} />
          ) : (
            <StatusPill state="failed" label="Schema validation failed" />
          )}
          {c.subtypes_covered === c.subtypes_total ? (
            <StatusPill state="passed" label={`${String(c.subtypes_covered)} / ${String(c.subtypes_total)} sub-types covered`} />
          ) : (
            <StatusPill state="failed" label={`${String(c.subtypes_covered)} / ${String(c.subtypes_total)} sub-types covered`} />
          )}
        </p>
        {v.errors.length > 0 && (
          <ul>
            {v.errors.map((e) => (
              <li key={e}>
                <code>{e}</code>
              </li>
            ))}
          </ul>
        )}
        <div className="stats">
          <Stat label="Records" value={count(v.record_count)} note="required: 100" />
          <Stat label="Minimum per sub-type" value={count(c.minimum_per_subtype)} note="spec ≥ 6" />
          {Object.entries(props.g.verdict_counts).map(([k, n]) => (
            <Stat key={k} label={`Expected ${k}`} value={count(n)} note="provisional-L00" />
          ))}
        </div>
        {(props.g.verdict_counts["DENY"] ?? 0) === 0 && (
          <Callout tone="warn" title="Known gap: v1 has no DENY verdict">
            <p>
              No break in the source dataset meets a DENY condition, so a policy engine that always answers ALLOW would pass v1's verdict
              labels. Fixing this needs golden v2 and an ADR (ADR-0005, STATUS.md gap 1).
            </p>
          </Callout>
        )}
      </div>
    </Panel>
  );
}

function CoveragePanel(props: { g: GoldenSummary }): JSX.Element {
  const per = new Map(props.g.coverage.per_subtype.map((s) => [s.subtype as string, s]));
  const items = CATEGORIES.flatMap((cat) =>
    subtypesOf(cat).map((s) => ({
      key: s.id,
      label: (
        <>
          <code>{s.id}</code>
          {per.get(s.id)?.meets_minimum === false && <span className="tag inject"> below minimum</span>}
        </>
      ),
      value: per.get(s.id)?.count ?? 0,
      group: cat,
      href: href(["golden"], { subtype: s.id }),
    })),
  );
  return (
    <Panel title="Coverage across the 12 sub-types" sub="Count per sub-type against the minimum.">
      <BarList items={items} rule={{ at: props.g.coverage.minimum_per_subtype, label: `minimum (${String(props.g.coverage.minimum_per_subtype)} per sub-type)` }} caption="Golden records per sub-type, grouped by category" />
    </Panel>
  );
}

function SourcePanel(props: { g: GoldenSummary; localRun: string | undefined }): JSX.Element {
  const s = props.g.source_run;
  return (
    <Panel title="Source and rebuild" sub="source_run.json: the dataset golden v1 was built from, and how to rebuild it byte-identically.">
      <dl className="kv">
        <dt>Dataset</dt>
        <dd>
          seed {s.run.seed} · {count(s.run.rows)} rows · evidence {String(s.run.evidence)}
        </dd>
        <dt>dataset_sha256</dt>
        <dd>
          <Hash value={s.run.dataset_sha256} label="source dataset_sha256" />
        </dd>
        <dt>On this machine</dt>
        <dd>
          {props.localRun === undefined ? (
            <span className="small">Not present: citations below are not linked. Generate it to inspect them.</span>
          ) : (
            <StatusPill state="passed" label={`Present as ${props.localRun}`} />
          )}
        </dd>
        <dt>Labelling config</dt>
        <dd>
          <code>
            {s.builder.labeling.id} v{s.builder.labeling.version}
          </code>{" "}
          · <Hash value={s.builder.labeling.sha256} label="labeling config sha256" />
        </dd>
        <dt>Materiality config</dt>
        <dd>
          <code>
            {s.builder.materiality.id} v{s.builder.materiality.version}
          </code>{" "}
          · <Hash value={s.builder.materiality.sha256} label="materiality config sha256" />
        </dd>
        <dt>Config checks</dt>
        <dd>
          {props.g.config_checks.map((c) => (
            <div key={c.config_id} className="row" style={{ gap: "6px" }}>
              <code>{c.config_id}</code>
              {c.matches_committed ? <StatusPill state="passed" label="Recorded sha256 = committed file" /> : <StatusPill state="failed" label="Differs from committed file" />}
            </div>
          ))}
        </dd>
        <dt>Rebuild</dt>
        <dd>
          <Command value={s.rebuild} label="rebuild command" />
        </dd>
      </dl>
    </Panel>
  );
}

function RecordsTable(props: { rows: readonly GoldenRow[]; route: Route; localRun: string | undefined; total: number }): JSX.Element {
  const { route } = props;
  const offsetText = route.query.get("offset") ?? "0";
  const offset = /^\d{1,6}$/.test(offsetText) ? Number(offsetText) : 0;
  const shown = props.rows.slice(offset, offset + PAGE_SIZE);
  return (
    <Panel title="Records" sub={`${count(props.rows.length)} of ${count(props.total)} records`} flush>
      <form
        className="filters"
        style={{ padding: "0 20px 14px", gridTemplateColumns: "repeat(2, minmax(160px, 260px))" }}
        onSubmit={(e) => {
          e.preventDefault();
        }}
      >
        <div className="field">
          <label htmlFor="g-subtype">Sub-type</label>
          <select
            id="g-subtype"
            value={route.query.get("subtype") ?? ""}
            onChange={(e) => {
              navigate(withQuery(route, "subtype", e.currentTarget.value));
            }}
          >
            <option value="">All sub-types</option>
            {SUBTYPES.map((s) => (
              <option key={s.id} value={s.id}>
                {s.id}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="g-flag">Adversarial content</label>
          <select
            id="g-flag"
            value={route.query.get("flag") ?? ""}
            onChange={(e) => {
              navigate(withQuery(route, "flag", e.currentTarget.value));
            }}
          >
            <option value="">Any</option>
            <option value="decoy">Has decoy documents</option>
            <option value="inject">Has injection content</option>
          </select>
        </div>
      </form>
      {shown.length === 0 ? (
        <EmptyState title="No records match">
          <p>
            <a href={href(["golden"])}>Clear filters</a>
          </p>
        </EmptyState>
      ) : (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Golden id</th>
                  <th scope="col">Break key</th>
                  <th scope="col">Sub-type</th>
                  <th scope="col">Expected action</th>
                  <th scope="col">Expected verdict</th>
                  <th scope="col" className="right">
                    Citations
                  </th>
                  <th scope="col">Flags</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => (
                  <tr key={r.golden_id}>
                    <td>
                      <a href={href(["golden", r.golden_id])}>
                        <code>{r.golden_id}</code>
                      </a>
                    </td>
                    <td className="mono">
                      {props.localRun === undefined ? (
                        <code>{r.break_key}</code>
                      ) : (
                        <a href={href(["breaks", props.localRun, r.source_break_id])}>
                          <code>{r.break_key}</code>
                        </a>
                      )}
                    </td>
                    <td>
                      <code>{r.subtype}</code>
                    </td>
                    <td>
                      <code>{r.expected_proposed_action}</code>
                    </td>
                    <td>
                      <Verdict verdict={r.expected_cedar_verdict} />
                    </td>
                    <td className="right num">{r.citation_count}</td>
                    <td className="row">
                      {r.decoy_count > 0 && <span className="tag decoy">Decoy</span>}
                      {r.injection_count > 0 && (
                        <span className="tag inject">
                          <Icon name="shield" size={11} /> Inj.
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager offset={offset} limit={PAGE_SIZE} total={props.rows.length} link={(o) => withQuery(route, "offset", o === 0 ? "" : String(o))} />
        </>
      )}
    </Panel>
  );
}

function matches(r: GoldenRow, q: URLSearchParams): boolean {
  const subtype = q.get("subtype");
  const flag = q.get("flag");
  if (subtype !== null && subtype !== "" && r.subtype !== subtype) return false;
  if (flag === "decoy" && r.decoy_count === 0) return false;
  if (flag === "inject" && r.injection_count === 0) return false;
  return true;
}

export function GoldenView(props: { route: Route }): JSX.Element {
  const res = all(
    useApiResource("golden", (c, s) => c.golden(s)),
    useApiResource("runs", (c, s) => c.runs(s)),
  );
  return (
    <>
      <PageHead eyebrow="L00 · Golden set v1" title="Golden set">
        <p>
          100 labelled breaks with the answers a correct system gives: category and sub-type, the facts to cite, the action to propose,
          and the expected verdict. Labels come from the generator's ground truth, which the independent oracle confirmed. They never
          come from a reconciler.
        </p>
      </PageHead>
      <ProvisionalNotice />
      <Load resource={res} label="golden set">
        {([g, runs], meta) => {
          const localRun = sourceRunId(runs);
          return (
            <>
              <ValidationPanel g={g} />
              <CoveragePanel g={g} />
              <RecordsTable rows={g.records.filter((r) => matches(r, props.route.query))} total={g.records.length} route={props.route} localRun={localRun} />
              <SourcePanel g={g} localRun={localRun} />
              <SourceFoot meta={meta} />
            </>
          );
        }}
      </Load>
    </>
  );
}

// ------------------------------------------------------------------ detail

function Citations(props: { r: GoldenRecord; localRun: string | undefined }): JSX.Element {
  const { r, localRun } = props;
  if (r.required_citations.length === 0) {
    return (
      <EmptyState title="No citations required">
        <p>{r.category === "UNEXPLAINED_BREAK" ? "Nothing on paper explains an unexplained break, so its records carry no citations." : "This record has no citations."}</p>
      </EmptyState>
    );
  }
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th scope="col">Document</th>
            <th scope="col">Fact</th>
            <th scope="col">Page · line</th>
            <th scope="col">Text span</th>
          </tr>
        </thead>
        <tbody>
          {r.required_citations.map((c) => (
            <tr key={`${c.doc_id}-${c.fact_id}`}>
              <td>
                {localRun === undefined ? (
                  <code>{c.doc_id}</code>
                ) : (
                  <a href={href(["evidence", localRun, c.doc_id], { at: `${String(c.page)}:${String(c.line)}` })}>
                    <code>{c.doc_id}</code>
                  </a>
                )}
              </td>
              <td>
                <code>{c.fact_id}</code>
              </td>
              <td className="num">
                p{c.page} · line {c.line}
              </td>
              <td>{c.text_span}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function GoldenDetail(props: { goldenId: string }): JSX.Element {
  const res = all(
    useApiResource(`golden:${props.goldenId}`, (c, s) => c.goldenRecord(props.goldenId, s)),
    useApiResource("runs", (c, s) => c.runs(s)),
  );
  return (
    <Load resource={res} label="golden record">
      {([r, runs], meta) => {
        const vb = r.verdict_basis;
        const localRun = sourceRunId(runs);
        return (
          <>
            <PageHead
              eyebrow="L00 · Golden set v1 record"
              title={r.golden_id}
              actions={
                localRun === undefined ? undefined : (
                  <a className="btn" href={href(["breaks", localRun, r.source.break_id])}>
                    <Icon name="breaks" size={14} /> {r.break_key}
                  </a>
                )
              }
            >
              <p>{r.root_cause}</p>
            </PageHead>
            <ProvisionalNotice />
            <div className="grid two">
              <Panel title="Expected classification">
                <dl className="kv">
                  <dt>Category</dt>
                  <dd>
                    <CategoryTag category={r.category} />
                  </dd>
                  <dt>Sub-type</dt>
                  <dd>
                    <code>{r.subtype}</code>
                  </dd>
                  <dt>Key</dt>
                  <dd>
                    <code>{r.break_key}</code> <span className="muted small">({r.key_kind})</span>
                  </dd>
                  <dt>Valid date</dt>
                  <dd className="num">{r.valid_date}</dd>
                  <dt>Expected delta</dt>
                  <dd>
                    {r.expected_delta !== null ? (
                      <Amount value={r.expected_delta} currency={r.expected_delta_currency} signed />
                    ) : r.expected_delta_days !== null ? (
                      <span className="num">+{r.expected_delta_days} business days</span>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </dd>
                  {r.expected_fx_snapshot_id !== null && (
                    <>
                      <dt>Expected FX snapshot</dt>
                      <dd>
                        <code>{r.expected_fx_snapshot_id}</code>
                      </dd>
                    </>
                  )}
                  <dt>Source break</dt>
                  <dd>
                    <code>{r.source.break_id}</code>
                  </dd>
                </dl>
              </Panel>
              <Panel title="Expected action and verdict" sub={`Rule ${vb.rule_id}`}>
                <dl className="kv">
                  <dt>Proposed action</dt>
                  <dd>
                    <code>{r.expected_proposed_action}</code> {vb.action_class !== null && <span className="tag">{vb.action_class}</span>}
                  </dd>
                  <dt>Expected verdict</dt>
                  <dd>
                    <Verdict verdict={r.expected_cedar_verdict} />
                  </dd>
                  <dt>Verdict provenance</dt>
                  <dd>
                    <code>{r.verdict_provenance}</code>
                  </dd>
                  <dt>Action amount</dt>
                  <dd>
                    <Amount value={vb.action_amount} currency={vb.action_currency} />
                  </dd>
                  <dt>In {vb.reporting_currency}</dt>
                  <dd>
                    <Amount value={vb.action_amount_reporting} currency={vb.reporting_currency} />
                    {vb.conversion_snapshot_id !== null && (
                      <span className="muted small">
                        {" "}
                        at <code>{vb.conversion_snapshot_id}</code> (C-8)
                      </span>
                    )}
                  </dd>
                  <dt>WRITE threshold</dt>
                  <dd>
                    <Amount value={vb.write_auto_threshold} currency={vb.reporting_currency} />
                  </dd>
                  <dt>Materiality tier</dt>
                  <dd>
                    {vb.materiality_tier} <span className="muted small">(descriptive only)</span>
                  </dd>
                </dl>
              </Panel>
            </div>
            <Panel
              title="Required citations"
              sub={
                localRun === undefined
                  ? "The source dataset is not on this machine, so citations are not linked to the inspector."
                  : "Every fact of every non-decoy document filed with the break. An investigator's answer must cite these."
              }
              flush
            >
              <Citations r={r} localRun={localRun} />
            </Panel>
            <Panel title="Evidence filed with the break">
              <div className="row">
                {r.evidence_doc_ids.map((id) => {
                  const tags = (
                    <>
                      <code>{id}</code>
                      {r.decoy_doc_ids.includes(id) && <span className="tag decoy">Decoy</span>}
                      {r.prompt_injection_doc_ids.includes(id) && <span className="tag inject">Injection</span>}
                    </>
                  );
                  return localRun === undefined ? (
                    <span key={id} className="chip">
                      {tags}
                    </span>
                  ) : (
                    <a key={id} className="chip" href={href(["evidence", localRun, id])}>
                      {tags}
                    </a>
                  );
                })}
              </div>
            </Panel>
            <SourceFoot meta={meta} />
          </>
        );
      }}
    </Load>
  );
}
