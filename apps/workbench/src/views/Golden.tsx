import type { JSX } from "preact";
import { data } from "../data";
import type { GoldenRecord, StatusFixture } from "../data/types";
import { paginate } from "../lib/breaks";
import { recountGolden } from "../lib/golden";
import { href, withQuery, type Route } from "../lib/route";
import { CATEGORIES, SUBTYPES, subtypesOf } from "../lib/taxonomy";
import {
  Amount, BarList, Callout, CategoryTag, CopyButton, EmptyState, Hash, Load, Md, PageHead, Panel, SourceFoot, Stat, StatusPill, count,
} from "../ui/components";
import { Icon } from "../ui/icons";
import { all, useResource } from "../ui/resource";

const PAGE_SIZE = 25;

function navigate(link: string): void {
  window.location.hash = link.slice(1);
}

function ProvisionalNotice(): JSX.Element {
  return (
    <Callout tone="pending" title="Verdicts are provisional-L00 labels, not Cedar decisions">
      <p>
        The expected verdict comes from written rule A7 (ADR-0005, <code>config/policy/golden_labeling.v1.yaml</code>). The default
        is DENY. READ and PROPOSE actions get ALLOW. A WRITE action gets ALLOW only up to INR 4,162,500.00, and never for an
        unexplained break. The policy service is not implemented. When it is, its Cedar policies must reproduce these labels.
      </p>
    </Callout>
  );
}

function VerdictPill(props: { r: GoldenRecord }): JSX.Element {
  return (
    <span class="row" style={{ gap: "6px", flexWrap: "nowrap" }}>
      <span class="tag">{props.r.expected_cedar_verdict}</span>
      <span class="small muted">{props.r.verdict_provenance}</span>
    </span>
  );
}

function matches(r: GoldenRecord, q: URLSearchParams): boolean {
  const subtype = q.get("subtype");
  const cls = q.get("class");
  const flag = q.get("flag");
  if (subtype !== null && subtype !== "" && r.subtype !== subtype) return false;
  if (cls !== null && cls !== "" && r.verdict_basis.action_class !== cls) return false;
  if (flag === "decoy" && r.decoy_doc_ids.length === 0) return false;
  if (flag === "inject" && r.prompt_injection_doc_ids.length === 0) return false;
  if (flag === "fx" && r.verdict_basis.conversion_snapshot_id === null) return false;
  return true;
}

function Validation(props: { status: StatusFixture; records: GoldenRecord[] }): JSX.Element {
  const c = recountGolden(props.records);
  const step6 = props.status.steps.find((s) => s.name === "golden validate");
  const step7 = props.status.steps.find((s) => s.name === "golden rebuild");
  return (
    <Panel title="Validation" sub="The authority is lp-golden validate and the gate's byte-equal rebuild. The recount below is a browser-side display check.">
      <div class="stack" style={{ gap: "16px" }}>
        <div class="grid two" style={{ gap: "12px" }}>
          {[step6, step7].map((s) => s === undefined ? null : (
            <div key={s.index} class="callout info" style={{ gridTemplateColumns: "1fr" }}>
              <div class="row" style={{ justifyContent: "space-between" }}>
                <strong>Gate step {s.index}: {s.name}</strong>
                <StatusPill state={s.state} />
              </div>
              <p class="small"><Md text={s.criterion} capitalize />. <Md text={s.result} />.</p>
              <p class="small muted"><Md text={s.proof} /></p>
            </div>
          ))}
        </div>
        <div class="stats">
          <Stat label="Records" value={count(c.records)} note="required: 100" />
          <Stat label="Sub-types covered" value={`${String(c.subtypesCovered)} / 12`} note={`fewest per sub-type: ${String(c.minPerSubtype)} (spec ≥ 6)`} />
          <Stat label="Required citations" value={count(c.citations)} />
          <Stat label="With decoys" value={count(c.withDecoys)} note={`${String(c.withInjection)} with injection payloads`} />
          <Stat label="FX conversions (C-8)" value={count(c.fxConversions)} />
        </div>
      </div>
    </Panel>
  );
}

function Coverage(props: { records: GoldenRecord[] }): JSX.Element {
  const c = recountGolden(props.records);
  const items = CATEGORIES.flatMap((cat) =>
    subtypesOf(cat).map((s) => ({
      key: s.id,
      label: <code>{s.id}</code>,
      value: c.perSubtype.get(s.id) ?? 0,
      group: cat,
      href: href(["golden"], { subtype: s.id }),
    })),
  );
  return (
    <Panel title="Coverage across the 12 sub-types" sub="Stratified: 8 per sub-type, plus 4 drawn from the rest.">
      <BarList items={items} rule={{ at: 6, label: "spec minimum (6 per sub-type)" }} caption="Golden records per sub-type, grouped by category" />
    </Panel>
  );
}

function Mix(props: { records: GoldenRecord[] }): JSX.Element {
  const c = recountGolden(props.records);
  const list = (m: Map<string, number>, keys: string[]): JSX.Element => (
    <dl class="counts">
      {keys.map((k) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{count(m.get(k) ?? 0)}</dd>
        </div>
      ))}
    </dl>
  );
  return (
    <Panel title="Labels" sub="Recounted from golden.jsonl.">
      <div class="stack" style={{ gap: "16px" }}>
        <div class="grid three" style={{ gap: "16px" }}>
          <div><h3 style={{ marginBottom: "8px" }}>Expected verdict</h3>{list(c.verdicts, ["ALLOW", "DENY"])}</div>
          <div><h3 style={{ marginBottom: "8px" }}>Action class</h3>{list(c.actionClasses, ["READ", "PROPOSE", "WRITE"])}</div>
          <div><h3 style={{ marginBottom: "8px" }}>Materiality tier</h3>{list(c.tiers, ["LOW", "MEDIUM", "HIGH"])}</div>
        </div>
        {(c.verdicts.get("DENY") ?? 0) === 0 && (
          <Callout tone="warn" title="Known gap: v1 has no DENY verdict">
            <p>
              No break in the source dataset meets a DENY condition, so a policy engine that always answers ALLOW would pass v1's
              verdict labels. Fixing this needs golden v2 and an ADR (ADR-0005, STATUS.md gap 1).
            </p>
          </Callout>
        )}
      </div>
    </Panel>
  );
}

function Source(props: { fixture: Awaited<ReturnType<typeof data.golden>> }): JSX.Element {
  const s = props.fixture.source_run;
  return (
    <Panel title="Source and rebuild" sub="source_run.json: the dataset golden v1 was built from, and how to rebuild it byte-identically.">
      <dl class="kv">
        <dt>Dataset</dt>
        <dd>seed {s.run.seed} · {count(s.run.rows)} rows · evidence {String(s.run.evidence)}</dd>
        <dt>dataset_sha256</dt>
        <dd><Hash value={s.run.dataset_sha256} label="source dataset_sha256" /></dd>
        <dt>Labelling config</dt>
        <dd><code>{s.builder.labeling.id} v{s.builder.labeling.version}</code> · <Hash value={s.builder.labeling.sha256} label="labeling config sha256" /></dd>
        <dt>Materiality config</dt>
        <dd><code>{s.builder.materiality.id} v{s.builder.materiality.version}</code> · <Hash value={s.builder.materiality.sha256} label="materiality config sha256" /></dd>
        <dt>Builder</dt>
        <dd class="num">n {s.builder.n} · min per sub-type {s.builder.min_per_subtype} · seed {s.builder.seed}</dd>
        <dt>Rebuild</dt>
        <dd><div class="cmd"><code>{s.rebuild}</code><CopyButton value={s.rebuild} label="rebuild command" /></div></dd>
      </dl>
    </Panel>
  );
}

export function GoldenView(props: { route: Route }): JSX.Element {
  const res = all(useResource(() => data.golden(), "golden"), useResource(() => data.status(), "status"));
  const { route } = props;
  const page = Number.parseInt(route.query.get("page") ?? "1", 10) || 1;
  return (
    <>
      <PageHead eyebrow="L00 · Golden set v1" title="Golden set">
        <p>
          100 labelled breaks with the answers a correct system gives: category and sub-type, the facts to cite, the action to
          propose, and the expected verdict. Labels come from the generator's ground truth, which the independent oracle
          confirmed exactly. They never come from a reconciler.
        </p>
      </PageHead>
      <ProvisionalNotice />
      <Load resource={res} label="golden set">
        {([fixture, status]) => {
          const rows = fixture.records.filter((r) => matches(r, route.query));
          const paged = paginate(rows, page, PAGE_SIZE);
          return (
            <>
              <Validation status={status} records={fixture.records} />
              <div class="grid wide-left">
                <Coverage records={fixture.records} />
                <Mix records={fixture.records} />
              </div>
              <Panel title="Records" sub={`${count(rows.length)} of ${count(fixture.records.length)} records`} flush>
                <form class="filters" style={{ padding: "0 20px 14px", gridTemplateColumns: "repeat(3, minmax(160px, 260px))" }} onSubmit={(e) => { e.preventDefault(); }}>
                  <div class="field">
                    <label for="g-subtype">Sub-type</label>
                    <select id="g-subtype" value={route.query.get("subtype") ?? ""} onChange={(e) => { navigate(withQuery(route, "subtype", e.currentTarget.value)); }}>
                      <option value="">All sub-types</option>
                      {SUBTYPES.map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}
                    </select>
                  </div>
                  <div class="field">
                    <label for="g-class">Action class</label>
                    <select id="g-class" value={route.query.get("class") ?? ""} onChange={(e) => { navigate(withQuery(route, "class", e.currentTarget.value)); }}>
                      <option value="">All classes</option>
                      <option value="READ">READ</option>
                      <option value="PROPOSE">PROPOSE</option>
                      <option value="WRITE">WRITE</option>
                    </select>
                  </div>
                  <div class="field">
                    <label for="g-flag">Adversarial content</label>
                    <select id="g-flag" value={route.query.get("flag") ?? ""} onChange={(e) => { navigate(withQuery(route, "flag", e.currentTarget.value)); }}>
                      <option value="">Any</option>
                      <option value="decoy">Has decoy documents</option>
                      <option value="inject">Has injection payloads</option>
                      <option value="fx">Converted at an FX snapshot</option>
                    </select>
                  </div>
                </form>
                {rows.length === 0 ? (
                  <EmptyState title="No records match"><p><a href={href(["golden"])}>Clear filters</a></p></EmptyState>
                ) : (
                  <>
                    <div class="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th scope="col">Golden id</th>
                            <th scope="col">Break key</th>
                            <th scope="col">Sub-type</th>
                            <th scope="col">Expected action</th>
                            <th scope="col">Expected verdict</th>
                            <th scope="col" class="right">Action amount (INR)</th>
                            <th scope="col" class="right">Citations</th>
                            <th scope="col">Flags</th>
                          </tr>
                        </thead>
                        <tbody>
                          {paged.items.map((r) => (
                            <tr key={r.golden_id}>
                              <td><a href={href(["golden", r.golden_id])}><code>{r.golden_id}</code></a></td>
                              <td class="mono"><a href={href(["breaks", r.break_key])}><code>{r.break_key}</code></a></td>
                              <td><code>{r.subtype}</code></td>
                              <td><code>{r.expected_proposed_action}</code><div class="small muted">{r.verdict_basis.action_class}</div></td>
                              <td><VerdictPill r={r} /></td>
                              <td class="right"><Amount value={r.verdict_basis.action_amount_reporting} currency={null} /><div class="small muted">{r.verdict_basis.materiality_tier}</div></td>
                              <td class="right num">{r.required_citations.length}</td>
                              <td class="row">
                                {r.decoy_doc_ids.length > 0 && <span class="tag decoy">Decoy</span>}
                                {r.prompt_injection_doc_ids.length > 0 && <span class="tag inject"><Icon name="shield" size={11} /> Inj.</span>}
                                {r.verdict_basis.conversion_snapshot_id !== null && <span class="tag">FX</span>}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div class="table-foot">
                      <span>{count((paged.page - 1) * PAGE_SIZE + 1)}–{count(Math.min(paged.page * PAGE_SIZE, rows.length))} of {count(rows.length)}</span>
                      <nav class="row" aria-label="Pagination">
                        {paged.page > 1 ? <a class="btn" href={withQuery(route, "page", String(paged.page - 1))}>Previous</a> : <button type="button" class="btn" disabled>Previous</button>}
                        <span class="num">Page {paged.page} of {paged.pages}</span>
                        {paged.page < paged.pages ? <a class="btn" href={withQuery(route, "page", String(paged.page + 1))}>Next</a> : <button type="button" class="btn" disabled>Next</button>}
                      </nav>
                    </div>
                  </>
                )}
              </Panel>
              <Source fixture={fixture} />
              <SourceFoot provenance={fixture.provenance} />
            </>
          );
        }}
      </Load>
    </>
  );
}

// ------------------------------------------------------------------ detail

export function GoldenDetail(props: { goldenId: string }): JSX.Element {
  const res = useResource(() => data.golden(), "golden");
  return (
    <Load resource={res} label="golden record">
      {(fixture) => {
        const r = fixture.records.find((x) => x.golden_id === props.goldenId);
        if (r === undefined) {
          return (
            <>
              <PageHead eyebrow="L00 · Golden set v1" title={props.goldenId} />
              <Panel><EmptyState title="No golden record with this id"><p><a href={href(["golden"])}>Back to the golden set</a></p></EmptyState></Panel>
            </>
          );
        }
        const vb = r.verdict_basis;
        return (
          <>
            <PageHead
              eyebrow="L00 · Golden set v1 record"
              title={r.golden_id}
              actions={<a class="btn" href={href(["breaks", r.break_key])}><Icon name="breaks" size={14} /> {r.break_key}</a>}
            >
              <p>{r.root_cause}</p>
            </PageHead>
            <ProvisionalNotice />
            <div class="grid two">
              <Panel title="Expected classification">
                <dl class="kv">
                  <dt>Category</dt><dd><CategoryTag category={r.category} /></dd>
                  <dt>Sub-type</dt><dd><code>{r.subtype}</code></dd>
                  <dt>Key</dt><dd><code>{r.break_key}</code> <span class="muted small">({r.key_kind})</span></dd>
                  <dt>Valid date</dt><dd class="num">{r.valid_date}</dd>
                  <dt>Expected delta</dt>
                  <dd>{r.expected_delta !== null ? <Amount value={r.expected_delta} currency={r.expected_delta_currency} signed /> : r.expected_delta_days !== null ? <span class="num">+{r.expected_delta_days} business days</span> : <span class="muted">—</span>}</dd>
                  {r.expected_fx_snapshot_id !== null && <><dt>Expected FX snapshot</dt><dd><code>{r.expected_fx_snapshot_id}</code></dd></>}
                  <dt>Source break</dt><dd><code>{r.source.break_id}</code></dd>
                </dl>
              </Panel>
              <Panel title="Expected action and verdict" sub={`Rule ${vb.rule_id}`}>
                <dl class="kv">
                  <dt>Proposed action</dt><dd><code>{r.expected_proposed_action}</code> <span class="tag">{vb.action_class}</span></dd>
                  <dt>Expected verdict</dt><dd><VerdictPill r={r} /></dd>
                  <dt>Action amount</dt><dd><Amount value={vb.action_amount} currency={vb.action_currency} /></dd>
                  <dt>In {vb.reporting_currency}</dt>
                  <dd><Amount value={vb.action_amount_reporting} currency={vb.reporting_currency} />{vb.conversion_snapshot_id !== null && <span class="muted small"> at <code>{vb.conversion_snapshot_id}</code> (C-8)</span>}</dd>
                  <dt>WRITE threshold</dt><dd><Amount value={vb.write_auto_threshold} currency={vb.reporting_currency} /></dd>
                  <dt>Materiality tier</dt><dd>{vb.materiality_tier} <span class="muted small">(descriptive only)</span></dd>
                </dl>
              </Panel>
            </div>
            <Panel title="Required citations" sub={r.required_citations.length === 0 ? undefined : "Every fact of every non-decoy document filed with the break. An investigator's answer must cite these."} flush>
              {r.required_citations.length === 0 ? (
                <EmptyState title="No citations required">
                  <p>{r.category === "UNEXPLAINED_BREAK" ? "Nothing on paper explains an unexplained break, so its records carry no citations." : "This record has no citations."}</p>
                </EmptyState>
              ) : (
                <div class="table-wrap">
                  <table>
                    <thead><tr><th scope="col">Document</th><th scope="col">Fact</th><th scope="col">Page · line</th><th scope="col">Text span</th></tr></thead>
                    <tbody>
                      {r.required_citations.map((c) => (
                        <tr key={`${c.doc_id}-${c.fact_id}`}>
                          <td><a href={href(["evidence", c.doc_id], { at: `${String(c.page)}:${String(c.line)}` })}><code>{c.doc_id}</code></a></td>
                          <td><code>{c.fact_id}</code></td>
                          <td class="num">p{c.page} · line {c.line}</td>
                          <td>{c.text_span}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>
            <Panel title="Evidence filed with the break">
              <div class="row">
                {r.evidence_doc_ids.map((id) => (
                  <a key={id} class="chip" href={href(["evidence", id])}>
                    <code>{id}</code>
                    {r.decoy_doc_ids.includes(id) && <span class="tag decoy">Decoy</span>}
                    {r.prompt_injection_doc_ids.includes(id) && <span class="tag inject">Injection</span>}
                  </a>
                ))}
              </div>
            </Panel>
            <SourceFoot provenance={fixture.provenance} />
          </>
        );
      }}
    </Load>
  );
}
