import { useState, type JSX } from "react";
import { useApiResource } from "../api/context";
import type { BreakDetail, BreakPage, BreakQuery, BreakSubtype, Finding, KeyKind, Meta, Money, RunList } from "../api/types";
import { href, withQuery, type Route } from "../lib/route";
import { CATEGORIES, CATEGORY_PRECEDENCE, SUBTYPES, humanize, isCategory, subtypeInfo, subtypesOf } from "../lib/taxonomy";
import { Callout, CategoryTag, EmptyState, Hash, Load, MoneyText, PageHead, Pager, Panel, SourceFoot, SyntheticTag, count, navigate } from "../ui/components";
import { Icon } from "../ui/icons";
import { NoRun, RunPicker, pickRun, pinRun } from "./runChoice";

export const PAGE_SIZE = 50;

/** R7: a permanent banner on every break screen. The API's own label semantics are quoted when present. */
export function GroundTruthBanner(props: { meta?: readonly Meta[] }): JSX.Element {
  const semantics = props.meta?.find((m) => m.label_semantics !== undefined && m.label_semantics !== null)?.label_semantics;
  return (
    <Callout tone="warn" title="Generator ground truth — not a detected break" role="note">
      <p>
        Manifest labels are synthetic test labels: what <code>lp-chaos</code> injected (<code>manifest/breaks.parquet</code>). No reconciler
        produced them, and reconcilers never read them. {semantics ?? ""}
      </p>
    </Callout>
  );
}

function Delta(props: { delta: Money | null; days: number | null }): JSX.Element {
  if (props.delta !== null) return <MoneyText money={props.delta} signed />;
  if (props.days !== null) {
    return (
      <span className="num">
        +{props.days} business day{props.days === 1 ? "" : "s"}
      </span>
    );
  }
  return <span className="muted">—</span>;
}

// ------------------------------------------------------------------ explorer

interface Filters {
  query: BreakQuery;
  invalid: string[];
}

const SUBTYPE_IDS = new Set<string>(SUBTYPES.map((s) => s.id));

/** Route query → API query. Unknown values are reported to the operator, never silently dropped or sent. */
export function filtersFromRoute(q: URLSearchParams): Filters {
  const invalid: string[] = [];
  const query: BreakQuery = { limit: PAGE_SIZE };
  const category = q.get("category");
  if (category !== null && category !== "") {
    if (isCategory(category)) query.category = category;
    else invalid.push(`category=${category}`);
  }
  const subtype = q.get("subtype");
  if (subtype !== null && subtype !== "") {
    if (SUBTYPE_IDS.has(subtype)) query.subtype = subtype as BreakSubtype;
    else invalid.push(`subtype=${subtype}`);
  }
  const kind = q.get("kind");
  if (kind !== null && kind !== "") {
    if (kind === "TXN" || kind === "BATCH") query.key_kind = kind satisfies KeyKind;
    else invalid.push(`kind=${kind}`);
  }
  const golden = q.get("golden");
  if (golden === "1") query.in_golden = true;
  else if (golden === "0") query.in_golden = false;
  else if (golden !== null && golden !== "") invalid.push(`golden=${golden}`);
  const text = q.get("q")?.trim();
  if (text !== undefined && text !== "") {
    if (text.length <= 64) query.q = text;
    else invalid.push("q longer than 64 characters");
  }
  const offset = q.get("offset");
  if (offset !== null && offset !== "") {
    if (/^\d{1,9}$/.test(offset)) query.offset = Number(offset);
    else invalid.push(`offset=${offset}`);
  }
  return { query, invalid };
}

function BreakTable(props: { page: BreakPage; route: Route }): JSX.Element {
  const p = props.page;
  if (p.items.length === 0) {
    return (
      <EmptyState title="No breaks match these filters">
        <p>
          <a href={href(["breaks"], { run: p.run_id })}>Clear all filters</a>
        </p>
      </EmptyState>
    );
  }
  return (
    <>
      <div className="table-wrap">
        <table>
          <caption className="visually-hidden">Injected breaks, {count(p.page.total)} matching</caption>
          <thead>
            <tr>
              <th scope="col">Break key</th>
              <th scope="col">Category</th>
              <th scope="col">Sub-type</th>
              <th scope="col">Valid date</th>
              <th scope="col" className="right">
                Delta
              </th>
              <th scope="col" className="right">
                Exposure
              </th>
              <th scope="col">Refs (G · B · GL)</th>
              <th scope="col">Golden</th>
            </tr>
          </thead>
          <tbody>
            {p.items.map((b) => (
              <tr key={b.break_id}>
                <td className="mono">
                  <a href={href(["breaks", p.run_id, b.break_id])}>
                    <code>{b.break_key}</code>
                  </a>
                </td>
                <td>
                  <CategoryTag category={b.category} />
                </td>
                <td>
                  <code>{b.subtype}</code>
                </td>
                <td className="num">{b.valid_date}</td>
                <td className="right">
                  <Delta delta={b.delta} days={b.delta_days} />
                </td>
                <td className="right">
                  <MoneyText money={b.exposure} />
                </td>
                <td className="num small">
                  {b.ref_counts.gateway} · {b.ref_counts.bank} · {b.ref_counts.gl}
                </td>
                <td>
                  {b.golden_id === null ? (
                    <span className="muted">—</span>
                  ) : (
                    <a href={href(["golden", b.golden_id])}>
                      <code>{b.golden_id}</code>
                    </a>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pager offset={p.page.offset} limit={p.page.limit} total={p.page.total} link={(o) => withQuery(props.route, "offset", o === 0 ? "" : String(o))} />
    </>
  );
}

function SearchBox(props: { route: Route }): JSX.Element {
  const current = props.route.query.get("q") ?? "";
  const [text, setText] = useState(current);
  return (
    <form
      role="search"
      className="field"
      onSubmit={(e) => {
        e.preventDefault();
        navigate(withQuery(props.route, "q", text.trim()));
      }}
    >
      <label htmlFor="q">Search keys and refs</label>
      <input
        id="q"
        type="search"
        maxLength={64}
        placeholder="SB00000027, GTX…, JE…, BRA…, DOC-…"
        value={text}
        onChange={(e) => {
          setText(e.currentTarget.value);
        }}
        aria-describedby="q-hint"
      />
      <span className="hint" id="q-hint">
        Press Enter. Matched by the API against keys, batches and references.
      </span>
    </form>
  );
}

function ExplorerBody(props: { runs: RunList; route: Route }): JSX.Element {
  const { route } = props;
  const requested = route.query.get("run") ?? undefined;
  const run = pickRun(props.runs, requested);
  const filters = filtersFromRoute(route.query);
  const key = JSON.stringify([run?.run_id, filters.query]);
  const res = useApiResource(`breaks:${key}`, (c, s) =>
    run === undefined || filters.invalid.length > 0 ? Promise.reject(new Error("unreachable: guarded below")) : c.breaks(run.run_id, filters.query, s),
  );
  if (run?.state !== "complete") {
    return (
      <Panel>
        <NoRun list={props.runs} requested={requested} />
      </Panel>
    );
  }
  const q = filters.query;
  const subtypeChoices = q.category === undefined || q.category === null ? SUBTYPES : subtypesOf(q.category);
  const linkRoute = pinRun(route, run.run_id);
  return (
    <>
      <Panel>
        <div className="stack" style={{ gap: "14px" }}>
          <div className="filters">
            <RunPicker list={props.runs} selected={run.run_id} route={linkRoute} id="break-run" />
            <SearchBox key={route.query.get("q") ?? ""} route={linkRoute} />
            <div className="field">
              <label htmlFor="subtype">Sub-type</label>
              <select
                id="subtype"
                value={q.subtype ?? ""}
                onChange={(e) => {
                  navigate(withQuery(linkRoute, "subtype", e.currentTarget.value));
                }}
              >
                <option value="">All sub-types</option>
                {CATEGORIES.filter((c) => subtypeChoices.some((s) => s.category === c)).map((c) => (
                  <optgroup key={c} label={humanize(c)}>
                    {subtypesOf(c).map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.id}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="kind">Key kind</label>
              <select
                id="kind"
                value={q.key_kind ?? ""}
                onChange={(e) => {
                  navigate(withQuery(linkRoute, "kind", e.currentTarget.value));
                }}
              >
                <option value="">TXN and BATCH</option>
                <option value="TXN">TXN (one transaction)</option>
                <option value="BATCH">BATCH (one settlement)</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="golden">Golden v1</label>
              <select
                id="golden"
                value={q.in_golden === true ? "1" : q.in_golden === false ? "0" : ""}
                onChange={(e) => {
                  navigate(withQuery(linkRoute, "golden", e.currentTarget.value));
                }}
              >
                <option value="">In golden or not</option>
                <option value="1">In golden v1</option>
                <option value="0">Not in golden v1</option>
              </select>
            </div>
          </div>
        </div>
      </Panel>
      {filters.invalid.length > 0 ? (
        <Panel>
          <EmptyState title="These filters are not valid" icon="alert">
            <p>
              Not sent to the API: <code>{filters.invalid.join(", ")}</code>.{" "}
              <a href={href(["breaks"], { run: run.run_id })}>Clear all filters</a>
            </p>
          </EmptyState>
        </Panel>
      ) : (
        <Load resource={res} label="breaks">
          {(page, meta) => (
            <>
              <div className="chips" role="group" aria-label="Category (counts are for the whole run)">
                <a className="chip" href={withQuery(linkRoute, "category", undefined)} aria-current={q.category === undefined ? "true" : undefined}>
                  All categories <span className="count">{count(page.total_in_run)}</span>
                </a>
                {CATEGORIES.map((c) => (
                  <a key={c} className="chip" href={withQuery(linkRoute, "category", c)} aria-current={q.category === c ? "true" : undefined}>
                    {humanize(c)} <span className="count">{count(page.facets.by_category[c] ?? 0)}</span>
                  </a>
                ))}
              </div>
              <Panel flush>
                <p className="visually-hidden" role="status" aria-live="polite">
                  {count(page.page.total)} breaks match
                </p>
                <BreakTable page={page} route={linkRoute} />
              </Panel>
              <SourceFoot meta={meta} />
            </>
          )}
        </Load>
      )}
    </>
  );
}

export function BreakExplorer(props: { route: Route }): JSX.Element {
  const runs = useApiResource("runs", (c, s) => c.runs(s));
  return (
    <>
      <PageHead eyebrow="L00 · Break explorer" title="Injected breaks" actions={<SyntheticTag label="Synthetic ground truth" />}>
        <p>
          Filter by the 7 categories (C-1) and the 12 generator sub-types that map onto them. Each break is keyed on one gateway
          transaction (<code>TXN:</code>) or one settlement batch (<code>BATCH:</code>), as defined in ADR-0002.
        </p>
      </PageHead>
      <GroundTruthBanner />
      <Load resource={runs} label="dataset runs">
        {(list) => <ExplorerBody runs={list} route={props.route} />}
      </Load>
    </>
  );
}

// ------------------------------------------------------------------ detail

function Lane(props: { title: string; sub: string; refs: readonly string[]; total: number; emptyNote: string }): JSX.Element {
  const empty = props.total === 0;
  return (
    <div className={`lane${empty ? " empty" : ""}`}>
      <div className="lane-head">
        <span className="lane-title">{props.title}</span>
        <span className="lane-sub num">
          {count(props.total)} ref{props.total === 1 ? "" : "s"}
        </span>
      </div>
      <span className="lane-sub">{props.sub}</span>
      {empty ? (
        <span className="small" style={{ color: "var(--partial-ink)" }}>
          {props.emptyNote}
        </span>
      ) : (
        <ul>
          {props.refs.map((r) => (
            <li key={r}>
              <code>{r}</code>
            </li>
          ))}
          {props.total > props.refs.length && <li className="small muted">+ {count(props.total - props.refs.length)} more in the manifest</li>}
        </ul>
      )}
    </div>
  );
}

function Arrow(): JSX.Element {
  return (
    <span className="flow-arrow" aria-hidden="true">
      <Icon name="arrow" size={18} />
    </span>
  );
}

function InjectionParams(props: { text: string }): JSX.Element {
  let pretty = props.text;
  try {
    pretty = JSON.stringify(JSON.parse(props.text) as unknown, null, 2);
  } catch {
    // Show the canonical JSON verbatim if it does not parse.
  }
  return <pre className="code">{pretty}</pre>;
}

function precedence(f: Finding): string {
  return isCategory(f.category) ? String(CATEGORY_PRECEDENCE.indexOf(f.category) + 1) : "?";
}

function BreakBody(props: { b: BreakDetail; runId: string; meta: readonly Meta[] }): JSX.Element {
  const { b, runId } = props;
  const info = subtypeInfo(b.subtype);
  const winner = b.contributing_findings[0];
  return (
    <>
      <PageHead
        eyebrow={`L00 · Break · ${b.break_id} · ${runId}`}
        title={b.break_key}
        actions={
          <>
            <SyntheticTag label="Manifest label" />
            {b.golden_id !== null && (
              <a className="btn" href={href(["golden", b.golden_id])}>
                <Icon name="golden" size={14} /> {b.golden_id}
              </a>
            )}
          </>
        }
      >
        <p>{info?.summary ?? ""}</p>
      </PageHead>
      <GroundTruthBanner meta={props.meta} />
      <div className="grid wide-left">
        <Panel title="Classification">
          <dl className="kv">
            <dt>Category</dt>
            <dd>
              <CategoryTag category={b.category} />
            </dd>
            <dt>Sub-type</dt>
            <dd>
              <code>{b.subtype}</code>
            </dd>
            <dt>Key kind</dt>
            <dd>
              <code>{b.key_kind}</code> {b.key_kind === "TXN" ? "· one gateway transaction" : "· one settlement batch"}
            </dd>
            <dt>Batch</dt>
            <dd>{b.batch_id === null ? <span className="muted">none</span> : <code>{b.batch_id}</code>}</dd>
            <dt>Valid date</dt>
            <dd className="num">{b.valid_date}</dd>
            <dt>Delta</dt>
            <dd>
              <Delta delta={b.delta} days={b.delta_days} />
            </dd>
            {b.fx_snapshot_id !== null && (
              <>
                <dt>FX snapshot</dt>
                <dd>
                  <code>{b.fx_snapshot_id}</code>
                </dd>
              </>
            )}
            <dt>Exposure</dt>
            <dd>
              <MoneyText money={b.exposure} /> <span className="muted small">{b.key_kind === "TXN" ? "row gross" : "batch net"}</span>
            </dd>
            <dt>Rows touched</dt>
            <dd className="num">{count(b.touched_refs_total)}</dd>
          </dl>
        </Panel>
        <Panel title="Root cause (generator text)">
          <div className="stack">
            <p>{b.root_cause_text}</p>
            <p className="small muted">Written by the generator when it injected the break. It is a test label, not an investigation result.</p>
          </div>
        </Panel>
      </div>
      <Panel
        title="Footprint across ledgers"
        sub="How the refs link: a gateway transaction (GTX…) settles in a batch (SB…); the bank credits the batch (bank line BRA…/BRB…); the ERP journals both, as journal_id:line_no."
      >
        <div className="flow">
          <Lane title="Gateway" sub="gateway_txn_ids" refs={b.gateway_txn_ids} total={b.ref_counts.gateway} emptyNote="No gateway row in the footprint." />
          <Arrow />
          <Lane title="Bank" sub="bank_line_refs (BRA… MT940, BRB… CSV)" refs={b.bank_line_refs} total={b.ref_counts.bank} emptyNote="No bank line: the credit is absent or not part of this key." />
          <Arrow />
          <Lane title="ERP general ledger" sub="gl_line_refs (journal_id:line_no)" refs={b.gl_line_refs} total={b.ref_counts.gl} emptyNote="No GL line: the journal is absent or not part of this key." />
        </div>
      </Panel>
      <Panel title="Contributing findings" sub="Every check that fired for this key, winner first. When several categories apply, C-2 precedence picks the winner." flush>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Check</th>
                <th scope="col">Category</th>
                <th scope="col">Sub-type</th>
                <th scope="col" className="right">
                  Delta
                </th>
                <th scope="col">FX snapshot</th>
                <th scope="col">Role</th>
              </tr>
            </thead>
            <tbody>
              {b.contributing_findings.map((f, i) => (
                <tr key={`${f.check_id}-${String(i)}`}>
                  <td>
                    <code>{f.check_id}</code>
                  </td>
                  <td>{humanize(f.category)}</td>
                  <td>
                    <code>{f.subtype}</code>
                  </td>
                  <td className="right">
                    <Delta delta={f.delta} days={f.delta_days} />
                  </td>
                  <td>{f.fx_snapshot_id === null ? <span className="muted">—</span> : <code>{f.fx_snapshot_id}</code>}</td>
                  <td>{i === 0 ? <span className="tag accent">Winner</span> : <span className="small muted">precedence {precedence(f)}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {winner !== undefined && winner.category !== b.category && (
          <div style={{ padding: "12px 20px" }}>
            <Callout tone="warn" title="Winner category differs from the break category" />
          </div>
        )}
      </Panel>
      <div className="grid two">
        <Panel title="Evidence filed with this break" sub={`${count(b.evidence_doc_count)} documents, decoys included.`}>
          {b.evidence_doc_ids.length === 0 ? (
            <EmptyState title="No evidence documents" />
          ) : (
            <div className="row">
              {b.evidence_doc_ids.map((id) => (
                <a key={id} className="chip" href={href(["evidence", runId, id])}>
                  <code>{id}</code>
                </a>
              ))}
            </div>
          )}
        </Panel>
        <Panel title="Injection parameters" sub="Canonical JSON recorded by the generator. Amounts and rates are strings.">
          <InjectionParams text={b.injection_params} />
        </Panel>
      </div>
      <div className="row small muted">
        <span>Break id</span>
        <Hash value={b.break_id} label="break id" />
      </div>
      <SourceFoot meta={props.meta} />
    </>
  );
}

export function BreakDetailView(props: { runId: string; breakId: string }): JSX.Element {
  const res = useApiResource(`break:${props.runId}:${props.breakId}`, (c, s) => c.breakDetail(props.runId, props.breakId, s));
  return (
    <Load resource={res} label="break">
      {(b, meta) => <BreakBody b={b} runId={props.runId} meta={meta} />}
    </Load>
  );
}
