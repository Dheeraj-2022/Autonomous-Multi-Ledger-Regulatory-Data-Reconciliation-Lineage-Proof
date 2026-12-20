import type { JSX } from "preact";
import { data } from "../data";
import type { CappedList, EvidenceDocument, ManifestBreak } from "../data/types";
import { countBy, filterFromQuery, matchesBreak, paginate, sortBreaks, type BreakFilter, type BreakSort } from "../lib/breaks";
import { href, withQuery, type Route } from "../lib/route";
import { CATEGORIES, CATEGORY_PRECEDENCE, SUBTYPES, humanize, isCategory, subtypeInfo, subtypesOf } from "../lib/taxonomy";
import {
  Amount, Callout, CategoryTag, EmptyState, Hash, Load, NoSnapshot, PageHead, Panel, SourceFoot, SyntheticTag, count,
} from "../ui/components";
import { Icon } from "../ui/icons";
import { all, useResource } from "../ui/resource";

const PAGE_SIZE = 50;

function navigate(link: string): void {
  window.location.hash = link.slice(1);
}

function ManifestNotice(): JSX.Element {
  return (
    <Callout tone="warn" title="Manifest-labelled ground truth, not detected breaks">
      <p>
        These rows are what the generator injected (<code>manifest/breaks.parquet</code>). They are evaluation truth. No
        reconciler produced them, and reconcilers never read them. The independent oracle found exactly this set from the
        ledgers alone: 500 of 500, with 0 missing, 0 extra and 0 mismatched (STATUS.md, gate step 4).
      </p>
    </Callout>
  );
}

function Delta(props: { b: { delta_amount: string | null; delta_currency: string | null; delta_days: number | null } }): JSX.Element {
  const { delta_amount: amount, delta_currency: ccy, delta_days: days } = props.b;
  if (amount !== null) return <Amount value={amount} currency={ccy} signed />;
  if (days !== null) return <span class="num">+{days} business day{days === 1 ? "" : "s"}</span>;
  return <span class="muted">—</span>;
}

function Footprint(props: { b: ManifestBreak }): JSX.Element {
  const part = (label: string, list: CappedList): JSX.Element => (
    <span title={`${label}: ${String(list.total)}`}>
      {label} <span class="num">{list.total}</span>
    </span>
  );
  return (
    <span class="row small" style={{ gap: "10px", flexWrap: "nowrap" }}>
      {part("G", props.b.gateway_txn_ids)}
      {part("B", props.b.bank_line_refs)}
      {part("GL", props.b.gl_line_refs)}
    </span>
  );
}

// ------------------------------------------------------------------ explorer

export function BreakExplorer(props: { route: Route }): JSX.Element {
  const res = useResource(() => data.breaks(), "breaks");
  const { route } = props;
  const filter = filterFromQuery(route.query);
  const sortParam = route.query.get("sort");
  const sort: BreakSort = sortParam === "date" || sortParam === "delta" ? sortParam : "key";
  const page = Number.parseInt(route.query.get("page") ?? "1", 10) || 1;

  return (
    <>
      <PageHead eyebrow="L00 · Break explorer" title="Injected breaks" actions={<SyntheticTag label="Synthetic ground truth" />}>
        <p>
          Filter by the 7 categories (C-1) and the 12 generator sub-types that map onto them. Each break is keyed on one gateway
          transaction (<code>TXN:</code>) or one settlement batch (<code>BATCH:</code>), as defined in ADR-0002.
        </p>
      </PageHead>
      <ManifestNotice />
      <Load resource={res} label="breaks">
        {(fixture) => {
          if (fixture === null) return <Panel><NoSnapshot /></Panel>;
          const anyCategory: BreakFilter = { ...filter };
          delete anyCategory.category;
          const base = fixture.breaks.filter((b) => matchesBreak(b, anyCategory));
          const byCategory = countBy(base, (b) => b.category);
          const rows = sortBreaks(fixture.breaks.filter((b) => matchesBreak(b, filter)), sort);
          const paged = paginate(rows, page, PAGE_SIZE);
          const subtypeChoices = filter.category !== undefined && isCategory(filter.category) ? subtypesOf(filter.category) : SUBTYPES;
          const anyFilter = Object.keys(filter).length > 0;
          return (
            <>
              <Panel>
                <div class="stack" style={{ gap: "14px" }}>
                  <div class="chips" role="group" aria-label="Category">
                    <a class="chip" href={withQuery(route, "category", undefined)} aria-current={filter.category === undefined ? "true" : undefined}>
                      All categories <span class="count">{count(base.length)}</span>
                    </a>
                    {CATEGORIES.map((c) => (
                      <a key={c} class="chip" href={withQuery(route, "category", c)} aria-current={filter.category === c ? "true" : undefined}>
                        {humanize(c)} <span class="count">{count(byCategory.get(c) ?? 0)}</span>
                      </a>
                    ))}
                  </div>
                  <form class="filters" role="search" onSubmit={(e) => { e.preventDefault(); }}>
                    <div class="field">
                      <label for="q">Search references</label>
                      <input
                        id="q"
                        type="search"
                        placeholder="SB00000027, GTX…, JE…:2, BRA…, DOC-…"
                        value={filter.q ?? ""}
                        onChange={(e) => { navigate(withQuery(route, "q", e.currentTarget.value.trim())); }}
                        aria-describedby="q-hint"
                      />
                      <span class="hint" id="q-hint">Press Enter. Matches keys, batches and the first {fixture.list_cap} refs per ledger.</span>
                    </div>
                    <div class="field">
                      <label for="subtype">Sub-type</label>
                      <select id="subtype" value={filter.subtype ?? ""} onChange={(e) => { navigate(withQuery(route, "subtype", e.currentTarget.value)); }}>
                        <option value="">All sub-types</option>
                        {CATEGORIES.filter((c) => subtypeChoices.some((s) => s.category === c)).map((c) => (
                          <optgroup key={c} label={humanize(c)}>
                            {subtypesOf(c).map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}
                          </optgroup>
                        ))}
                      </select>
                    </div>
                    <div class="field">
                      <label for="kind">Key kind</label>
                      <select id="kind" value={filter.kind ?? ""} onChange={(e) => { navigate(withQuery(route, "kind", e.currentTarget.value)); }}>
                        <option value="">TXN and BATCH</option>
                        <option value="TXN">TXN (one transaction)</option>
                        <option value="BATCH">BATCH (one settlement)</option>
                      </select>
                    </div>
                    <div class="field">
                      <label for="sort">Sort by</label>
                      <select id="sort" value={sort} onChange={(e) => { navigate(withQuery(route, "sort", e.currentTarget.value === "key" ? "" : e.currentTarget.value)); }}>
                        <option value="key">Break key</option>
                        <option value="date">Valid date</option>
                        <option value="delta">Largest |delta| (exact)</option>
                      </select>
                    </div>
                    <label class="check" style={{ paddingBottom: "7px" }}>
                      <input type="checkbox" checked={filter.golden === true} onChange={(e) => { navigate(withQuery(route, "golden", e.currentTarget.checked ? "1" : "")); }} />
                      In golden v1
                    </label>
                  </form>
                </div>
              </Panel>
              <Panel flush>
                <p class="visually-hidden" role="status" aria-live="polite">{count(rows.length)} breaks match</p>
                {rows.length === 0 ? (
                  <EmptyState title="No breaks match these filters">
                    <p><a href={href(["breaks"])}>Clear all filters</a></p>
                  </EmptyState>
                ) : (
                  <>
                    <div class="table-wrap">
                      <table>
                        <caption class="visually-hidden">Injected breaks, {count(rows.length)} matching</caption>
                        <thead>
                          <tr>
                            <th scope="col">Break key</th>
                            <th scope="col">Category</th>
                            <th scope="col">Sub-type</th>
                            <th scope="col">Valid date</th>
                            <th scope="col" class="right">Delta</th>
                            <th scope="col">Footprint</th>
                            <th scope="col">Golden</th>
                          </tr>
                        </thead>
                        <tbody>
                          {paged.items.map((b) => (
                            <tr key={b.break_key}>
                              <td class="mono"><a href={href(["breaks", b.break_key])}><code>{b.break_key}</code></a></td>
                              <td><CategoryTag category={b.category} /></td>
                              <td><code>{b.subtype}</code></td>
                              <td class="num">{b.valid_date}</td>
                              <td class="right"><Delta b={b} /></td>
                              <td><Footprint b={b} /></td>
                              <td>{b.golden_id === null ? <span class="muted">—</span> : <a href={href(["golden", b.golden_id])}><code>{b.golden_id.replace("golden-v1-", "#")}</code></a>}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div class="table-foot">
                      <span>
                        {count((paged.page - 1) * PAGE_SIZE + 1)}–{count(Math.min(paged.page * PAGE_SIZE, rows.length))} of {count(rows.length)}
                        {anyFilter && <> · <a href={href(["breaks"])}>clear filters</a></>}
                        {" · "}Footprint = gateway (G), bank (B) and GL refs
                      </span>
                      <nav class="row" aria-label="Pagination">
                        {paged.page > 1 ? <a class="btn" href={withQuery(route, "page", String(paged.page - 1))}>Previous</a> : <button type="button" class="btn" disabled>Previous</button>}
                        <span class="num">Page {paged.page} of {paged.pages}</span>
                        {paged.page < paged.pages ? <a class="btn" href={withQuery(route, "page", String(paged.page + 1))}>Next</a> : <button type="button" class="btn" disabled>Next</button>}
                      </nav>
                    </div>
                  </>
                )}
              </Panel>
              <SourceFoot provenance={fixture.provenance} />
            </>
          );
        }}
      </Load>
    </>
  );
}

// ------------------------------------------------------------------ detail

function Lane(props: { title: string; sub: string; list: CappedList; emptyNote: string; cap: number }): JSX.Element {
  const empty = props.list.total === 0;
  return (
    <div class={`lane${empty ? " empty" : ""}`}>
      <div class="lane-head">
        <span class="lane-title">{props.title}</span>
        <span class="lane-sub num">{count(props.list.total)} ref{props.list.total === 1 ? "" : "s"}</span>
      </div>
      <span class="lane-sub">{props.sub}</span>
      {empty ? (
        <span class="small" style={{ color: "var(--partial-ink)" }}>{props.emptyNote}</span>
      ) : (
        <ul>
          {props.list.items.map((r) => <li key={r}><code>{r}</code></li>)}
          {props.list.total > props.cap && <li class="small muted">+ {count(props.list.total - props.cap)} more in the manifest</li>}
        </ul>
      )}
    </div>
  );
}

function Arrow(): JSX.Element {
  return <span class="flow-arrow" aria-hidden="true"><Icon name="arrow" size={18} /></span>;
}

function InjectionParams(props: { text: string }): JSX.Element {
  let pretty = props.text;
  try {
    pretty = JSON.stringify(JSON.parse(props.text) as unknown, null, 2);
  } catch {
    // Show the canonical JSON verbatim if it does not parse.
  }
  return <pre class="code">{pretty}</pre>;
}

export function BreakDetail(props: { breakKey: string }): JSX.Element {
  const res = all(useResource(() => data.breaks(), "breaks"), useResource(() => data.documents(), "documents"));
  return (
    <Load resource={res} label="break">
      {([fixture, docs]) => {
        if (fixture === null) return <><PageHead eyebrow="L00 · Break" title={props.breakKey} /><Panel><NoSnapshot /></Panel></>;
        const b = fixture.breaks.find((x) => x.break_key === props.breakKey);
        if (b === undefined) {
          return (
            <>
              <PageHead eyebrow="L00 · Break" title={props.breakKey} />
              <Panel><EmptyState title="No break with this key in the manifest"><p><a href={href(["breaks"])}>Back to the explorer</a></p></EmptyState></Panel>
            </>
          );
        }
        const info = subtypeInfo(b.subtype);
        const docIndex = new Map<string, EvidenceDocument>((docs?.documents ?? []).map((d) => [d.doc_id, d]));
        const winner = b.contributing_findings[0];
        return (
          <>
            <PageHead
              eyebrow={`L00 · Break · ${b.break_id}`}
              title={b.break_key}
              actions={<><SyntheticTag label="Manifest label" />{b.golden_id !== null && <a class="btn" href={href(["golden", b.golden_id])}><Icon name="golden" size={14} /> {b.golden_id}</a>}</>}
            >
              <p>{info?.summary ?? ""}</p>
            </PageHead>
            <ManifestNotice />
            <div class="grid wide-left">
              <Panel title="Classification">
                <dl class="kv">
                  <dt>Category</dt><dd><CategoryTag category={b.category} /></dd>
                  <dt>Sub-type</dt><dd><code>{b.subtype}</code></dd>
                  <dt>Key kind</dt><dd><code>{b.key_kind}</code> {b.key_kind === "TXN" ? "· one gateway transaction" : "· one settlement batch"}</dd>
                  <dt>Batch</dt><dd>{b.batch_id === null ? <span class="muted">none</span> : <code>{b.batch_id}</code>}</dd>
                  <dt>Valid date</dt><dd class="num">{b.valid_date} {b.key_kind === "BATCH" ? <span class="muted small">(expected settlement)</span> : <span class="muted small">(business date)</span>}</dd>
                  <dt>Delta</dt><dd><Delta b={b} /></dd>
                  {b.fx_snapshot_id !== null && <><dt>ERP FX snapshot</dt><dd><code>{b.fx_snapshot_id}</code></dd></>}
                  <dt>Exposure</dt><dd><Amount value={b.exposure_amount} currency={b.exposure_currency} /> <span class="muted small">{b.key_kind === "TXN" ? "row gross" : "batch net"}</span></dd>
                  <dt>Rows touched</dt><dd class="num">{count(b.touched_refs_total)}</dd>
                </dl>
              </Panel>
              <Panel title="Root cause (generator text)">
                <div class="stack">
                  <p>{b.root_cause_text}</p>
                  <p class="small muted">Written by the generator when it injected the break. It is a test label, not an investigation result.</p>
                </div>
              </Panel>
            </div>
            <Panel title="Footprint across ledgers" sub={`The money trail of this ${b.key_kind === "TXN" ? "transaction" : "batch"}: gateway rows settle in a batch, the bank credits the batch, and the ERP journals both.`}>
              <div class="flow">
                <Lane title="Gateway" sub="gateway_txn_ids" list={b.gateway_txn_ids} cap={fixture.list_cap} emptyNote="No gateway row in the footprint." />
                <Arrow />
                <Lane title="Bank" sub="bank_line_refs (BRA… MT940, BRB… CSV)" list={b.bank_line_refs} cap={fixture.list_cap} emptyNote="No bank line: the credit is absent or not part of this key." />
                <Arrow />
                <Lane title="ERP general ledger" sub="gl_line_refs (journal:line)" list={b.gl_line_refs} cap={fixture.list_cap} emptyNote="No GL line: the journal is absent or not part of this key." />
              </div>
            </Panel>
            <Panel title="Contributing findings" sub="Every check that fired for this key, winner first. When several categories apply, C-2 precedence picks the winner." flush>
              <div class="table-wrap">
                <table>
                  <thead><tr><th scope="col">Check</th><th scope="col">Category</th><th scope="col">Sub-type</th><th scope="col" class="right">Delta</th><th scope="col">FX snapshot</th><th scope="col">Role</th></tr></thead>
                  <tbody>
                    {b.contributing_findings.map((f, i) => (
                      <tr key={`${f.check_id}-${String(i)}`}>
                        <td><code>{f.check_id}</code></td>
                        <td>{humanize(f.category)}</td>
                        <td><code>{f.subtype}</code></td>
                        <td class="right"><Delta b={f} /></td>
                        <td>{f.fx_snapshot_id === null ? <span class="muted">—</span> : <code>{f.fx_snapshot_id}</code>}</td>
                        <td>{i === 0 ? <span class="tag accent">Winner</span> : <span class="small muted">precedence {isCategory(f.category) ? CATEGORY_PRECEDENCE.indexOf(f.category) + 1 : "?"}</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {winner !== undefined && winner.category !== b.category && (
                <div style={{ padding: "12px 20px" }}><Callout tone="warn" title="Winner category differs from the break category" /></div>
              )}
            </Panel>
            <div class="grid two">
              <Panel title="Evidence filed with this break" sub={b.evidence_doc_ids.length === 0 ? "No documents." : `${String(b.evidence_doc_ids.length)} documents, decoys included.`} flush>
                {b.evidence_doc_ids.length === 0 ? (
                  <EmptyState title="No evidence documents" />
                ) : (
                  <div class="table-wrap">
                    <table>
                      <thead><tr><th scope="col">Document</th><th scope="col">Kind</th><th scope="col">Labels</th></tr></thead>
                      <tbody>
                        {b.evidence_doc_ids.map((id) => {
                          const d = docIndex.get(id);
                          return (
                            <tr key={id}>
                              <td>{d === undefined ? <code>{id}</code> : <a href={href(["evidence", id])}><code>{id}</code></a>}</td>
                              <td>{d === undefined ? <span class="muted small">not in snapshot</span> : humanize(d.kind)}</td>
                              <td class="row">
                                {d?.is_decoy === true && <span class="tag decoy">Decoy</span>}
                                {d?.has_prompt_injection === true && <span class="tag inject"><Icon name="shield" size={12} /> Injection</span>}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </Panel>
              <Panel title="Injection parameters" sub="Canonical JSON recorded by the generator. Amounts and rates are strings.">
                <InjectionParams text={b.injection_params} />
              </Panel>
            </div>
            <div class="row small muted">
              <span>Break id</span><Hash value={b.break_id} label="break id" />
            </div>
            <SourceFoot provenance={fixture.provenance} />
          </>
        );
      }}
    </Load>
  );
}
