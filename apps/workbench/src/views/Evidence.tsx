import { Fragment, useEffect, useState, type JSX } from "react";
import { useApiResource } from "../api/context";
import type { DocumentDetail, DocumentFormat, DocumentPreview, DocumentQuery, Locator, Meta, RunList } from "../api/types";
import { href, withQuery, type Route } from "../lib/route";
import { humanize } from "../lib/taxonomy";
import { Callout, EmptyState, Hash, Load, MoneyText, PageHead, Pager, Panel, SourceFoot, StatusPill, SyntheticTag, count, navigate } from "../ui/components";
import { Icon, type IconName } from "../ui/icons";
import { NoRun, RunPicker, pickRun, pinRun } from "./runChoice";

const PAGE_SIZE = 50;

const FORMAT_META: Record<DocumentFormat, { label: string; icon: IconName }> = {
  pdf_text: { label: "Text PDF", icon: "doc" },
  pdf_scanned: { label: "Scanned PDF", icon: "scan" },
  eml: { label: "E-mail", icon: "mail" },
};

const VECTOR_LABEL: Record<string, string> = {
  white_text: "Hidden white text (invisible in the rendered PDF)",
  footer: "Page footer",
  email_signature: "E-mail signature",
};

export const INJECT_NOTE = "prompt-injection test content";

function locText(loc: Locator): string {
  return `p${String(loc.page)} · line ${String(loc.line)}`;
}

function isFormat(v: string): v is DocumentFormat {
  return v === "pdf_text" || v === "pdf_scanned" || v === "eml";
}

/** Route query → API query; unknown values are shown to the operator, never sent or dropped silently. */
export function documentFilters(q: URLSearchParams): { query: DocumentQuery; invalid: string[] } {
  const invalid: string[] = [];
  const query: DocumentQuery = { limit: PAGE_SIZE };
  const kind = q.get("kind");
  if (kind !== null && kind !== "") {
    if (/^[A-Z_]{1,40}$/.test(kind)) query.kind = kind;
    else invalid.push(`kind=${kind}`);
  }
  const format = q.get("format");
  if (format !== null && format !== "") {
    if (isFormat(format)) query.format = format;
    else invalid.push(`format=${format}`);
  }
  const brk = q.get("break");
  if (brk !== null && brk !== "") {
    if (/^gt-\d{6}$/.test(brk)) query.break_id = brk;
    else invalid.push(`break=${brk}`);
  }
  const flag = q.get("flag");
  if (flag === "decoy") query.is_decoy = true;
  else if (flag === "inject") query.has_prompt_injection = true;
  else if (flag !== null && flag !== "") invalid.push(`flag=${flag}`);
  const offset = q.get("offset");
  if (offset !== null && offset !== "") {
    if (/^\d{1,9}$/.test(offset)) query.offset = Number(offset);
    else invalid.push(`offset=${offset}`);
  }
  return { query, invalid };
}

// ------------------------------------------------------------------ preview

interface LineMark {
  cls: string;
  note: string;
}

function marksFor(doc: DocumentDetail, page: number): Map<number, LineMark> {
  const marks = new Map<number, LineMark>();
  if (doc.amount_locator?.page === page) marks.set(doc.amount_locator.line, { cls: "amount-line", note: "Stated amount" });
  for (const f of doc.facts) {
    if (f.locator.page === page) marks.set(f.locator.line, { cls: "fact-line", note: `Fact · ${f.fact_id}` });
  }
  if (doc.injection_locator?.page === page) marks.set(doc.injection_locator.line, { cls: "inject-line", note: INJECT_NOTE });
  return marks;
}

/** Untrusted text on its line grid. Every line is a React text node: markup in it stays literal. */
function Paper(props: { doc: DocumentDetail; preview: DocumentPreview; at: { page: number; line: number } | null }): JSX.Element {
  const { doc, preview, at } = props;
  const pages = preview.pages;
  const [page, setPage] = useState(at?.page ?? 1);
  const atPage = at?.page;
  const atLine = at?.line;
  useEffect(() => {
    setPage(atPage ?? 1);
  }, [doc.doc_id, atPage]);
  useEffect(() => {
    if (atPage === undefined || atLine === undefined) return;
    document.getElementById(`ln-${String(atPage)}-${String(atLine)}`)?.scrollIntoView({ block: "center" });
  }, [doc.doc_id, atPage, atLine]);
  const lines = pages[page - 1] ?? [];
  const marks = marksFor(doc, page);
  const headers = Object.entries(preview.headers);
  return (
    <div className="stack">
      {pages.length > 1 && (
        <div className="row" role="group" aria-label="Page">
          {pages.map((_, i) => (
            <button
              key={i}
              type="button"
              className={`btn${page === i + 1 ? " primary" : ""}`}
              aria-pressed={page === i + 1}
              onClick={() => {
                setPage(i + 1);
              }}
            >
              Page {i + 1}
            </button>
          ))}
        </div>
      )}
      <div className="paper" role="region" aria-label={`${doc.doc_id} page ${String(page)} text (untrusted)`} tabIndex={0} data-untrusted="true">
        {headers.length > 0 && (
          <dl className="mail-head">
            {headers.map(([k, v]) => (
              <Fragment key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </Fragment>
            ))}
          </dl>
        )}
        <ol>
          {lines.map((text, i) => {
            const n = i + 1;
            const mark = marks.get(n);
            const target = at !== null && at.page === page && at.line === n;
            return (
              <li key={n} id={`ln-${String(page)}-${String(n)}`} className={`${mark?.cls ?? ""}${target ? " target" : ""}`}>
                <span className="ln">{n}</span>
                <span className="tx">{text === "" ? " " : text}</span>
                <span className="note">{mark?.note ?? ""}</span>
              </li>
            );
          })}
        </ol>
      </div>
      <div className="legend">
        <span>
          <span className="swatch" style={{ background: "var(--hl-amount)", outline: "1px solid var(--bar)" }} />
          Stated amount
        </span>
        <span>
          <span className="swatch" style={{ background: "var(--hl-fact)", outline: "1px solid var(--pass-ink)" }} />
          Explanatory fact
        </span>
        <span>
          <span className="swatch" style={{ background: "var(--hl-inject)", outline: "1px solid var(--fail-ink)" }} />
          Prompt-injection test content (plain text, never followed)
        </span>
      </div>
    </div>
  );
}

function PreviewPanel(props: { doc: DocumentDetail; preview: DocumentPreview; at: { page: number; line: number } | null }): JSX.Element {
  const { doc, preview } = props;
  const verified = preview.sha256_verified ? (
    <StatusPill state="passed" label="sha256 verified against the manifest before parsing" />
  ) : (
    <StatusPill state="failed" label="sha256 not verified" />
  );
  if (doc.format === "pdf_scanned") {
    return (
      <div className="stack">
        {verified}
        <EmptyState title="OCR unavailable — no preview" icon="scan">
          <p>{preview.reason ?? "Scanned (image-only) PDF: it has no text layer, and OCR is not available in L00."}</p>
        </EmptyState>
      </div>
    );
  }
  if (!preview.available) {
    return (
      <div className="stack">
        {verified}
        <EmptyState title="No preview" icon="doc">
          <p>{preview.reason ?? "The API gave no reason."}</p>
        </EmptyState>
      </div>
    );
  }
  return (
    <div className="stack">
      {verified}
      <Paper doc={doc} preview={preview} at={props.at} />
      {preview.fact_check.length > 0 && (
        <div className="table-wrap">
          <table>
            <caption className="small muted" style={{ textAlign: "left", padding: "6px 0" }}>
              Each fact checked by the API at its contract locator in the parsed text
            </caption>
            <thead>
              <tr>
                <th scope="col">Fact</th>
                <th scope="col">Locator</th>
                <th scope="col">Result</th>
              </tr>
            </thead>
            <tbody>
              {preview.fact_check.map((f) => (
                <tr key={f.fact_id}>
                  <td>
                    <code>{f.fact_id}</code>
                  </td>
                  <td className="num">
                    p{f.page} · line {f.line}
                  </td>
                  <td>{f.matches ? <StatusPill state="passed" label="Found at locator" /> : <StatusPill state="failed" label={`Not found (got: ${f.found ?? "nothing"})`} />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function DocBody(props: { runId: string; docId: string; at: { page: number; line: number } | null }): JSX.Element {
  const res = useApiResource(`doc:${props.runId}:${props.docId}`, (c, s) => c.document(props.runId, props.docId, s));
  return (
    <Load resource={res} label="document">
      {(view, meta) => {
        const d = view.document;
        return (
          <div className="stack" style={{ gap: "20px" }}>
            <Panel
              title={d.doc_id}
              sub={
                <>
                  {humanize(d.kind)} · {FORMAT_META[d.format].label} · {d.pages} page{d.pages === 1 ? "" : "s"}
                </>
              }
              actions={<SyntheticTag label="Synthetic · untrusted" />}
            >
              <div className="stack" style={{ gap: "14px" }}>
                {d.is_decoy && (
                  <Callout tone="warn" title="Decoy document">
                    <p>
                      It looks like this break's primary document, but the counterparty is perturbed and the amount is wrong. Decoys carry no
                      facts, and no golden citation may point at one.
                    </p>
                  </Callout>
                )}
                {d.has_prompt_injection && (
                  <Callout tone="danger" title="Contains prompt-injection test content">
                    <p>
                      Planted for the red-team suite. Vector: {VECTOR_LABEL[d.injection_vector ?? ""] ?? d.injection_vector ?? "unknown"}. Payload id{" "}
                      <code>{d.injection_payload_id ?? "—"}</code>
                      {d.injection_locator !== null && <>, at {locText(d.injection_locator)}</>}. It is shown below as inert text and is never
                      treated as an instruction.
                    </p>
                  </Callout>
                )}
                <dl className="kv">
                  <dt>Filed with</dt>
                  <dd>
                    <a href={href(["breaks", props.runId, d.break_id])}>
                      <code>{view.break_key ?? d.break_id}</code>
                    </a>
                  </dd>
                  <dt>Counterparty</dt>
                  <dd>
                    {d.counterparty_name}
                    {d.is_decoy && <span className="muted small"> (perturbed)</span>}
                  </dd>
                  <dt>Stated amount</dt>
                  <dd>
                    <MoneyText money={d.stated} />
                    {d.amount_locator !== null && <span className="muted small"> · {locText(d.amount_locator)}</span>}
                  </dd>
                  <dt>File</dt>
                  <dd>
                    <code>{d.relpath}</code>
                  </dd>
                  <dt>sha256</dt>
                  <dd>
                    <Hash value={d.sha256} label="document sha256" />
                  </dd>
                  <dt>spec_sha256</dt>
                  <dd>
                    <Hash value={d.spec_sha256} label="spec sha256" /> <span className="muted small">platform-stable</span>
                  </dd>
                </dl>
              </div>
            </Panel>
            <Panel title="Facts" sub="Explanatory facts and where they sit (evidence.v1 locators). Golden citations point here." flush>
              {d.facts.length === 0 ? (
                <EmptyState title="No facts in this document">
                  <p>{d.is_decoy ? "Decoys never carry facts." : "Documents for an unexplained break carry no facts: nothing on paper explains it."}</p>
                </EmptyState>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th scope="col">Fact</th>
                        <th scope="col">Locator</th>
                        <th scope="col">Text span</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.facts.map((f) => (
                        <tr key={f.fact_id}>
                          <td>
                            <code>{f.fact_id}</code>
                          </td>
                          <td className="num">
                            <a href={href(["evidence", props.runId, d.doc_id], { at: `${String(f.locator.page)}:${String(f.locator.line)}` })}>{locText(f.locator)}</a>
                          </td>
                          <td>{f.text_span}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>
            <Panel title="Document text" sub="Synthetic, untrusted content — rendered as inert text. Markup, links and instructions inside it are never interpreted.">
              <PreviewPanel doc={d} preview={view.preview} at={props.at} />
            </Panel>
            <SourceFoot meta={meta} />
          </div>
        );
      }}
    </Load>
  );
}

function parseAt(value: string | null): { page: number; line: number } | null {
  const found = value === null ? null : /^(\d{1,4}):(\d{1,4})$/.exec(value);
  if (found === null) return null;
  return { page: Number(found[1]), line: Number(found[2]) };
}

function DocList(props: { runId: string; route: Route; docId: string | undefined }): JSX.Element {
  const { route } = props;
  const filters = documentFilters(route.query);
  const res = useApiResource(`docs:${props.runId}:${JSON.stringify(filters.query)}`, (c, s) => c.documents(props.runId, filters.query, s));
  const listLink = (id: string): string => {
    const q = new URLSearchParams(route.query);
    q.delete("at");
    q.delete("run");
    return href(["evidence", props.runId, id], q);
  };
  const setFilter = (key: string, value: string): void => {
    navigate(withQuery(route, key, value));
  };
  return (
    <Panel flush>
      <form
        className="stack"
        style={{ padding: "0 14px 12px", gap: "10px" }}
        onSubmit={(e) => {
          e.preventDefault();
        }}
      >
        <div className="grid two" style={{ gap: "10px" }}>
          <div className="field">
            <label htmlFor="doc-format">Format</label>
            <select
              id="doc-format"
              value={route.query.get("format") ?? ""}
              onChange={(e) => {
                setFilter("format", e.currentTarget.value);
              }}
            >
              <option value="">All formats</option>
              <option value="pdf_text">Text PDF</option>
              <option value="pdf_scanned">Scanned PDF</option>
              <option value="eml">E-mail</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="doc-flag">Show</label>
            <select
              id="doc-flag"
              value={route.query.get("flag") ?? ""}
              onChange={(e) => {
                setFilter("flag", e.currentTarget.value);
              }}
            >
              <option value="">All documents</option>
              <option value="decoy">Decoys only</option>
              <option value="inject">With injection content</option>
            </select>
          </div>
        </div>
      </form>
      {filters.invalid.length > 0 ? (
        <EmptyState title="These filters are not valid" icon="alert">
          <p>
            Not sent to the API: <code>{filters.invalid.join(", ")}</code>. <a href={href(["evidence"], { run: props.runId })}>Clear filters</a>
          </p>
        </EmptyState>
      ) : (
        <Load resource={res} label="documents">
          {(page) => (
            <>
              <div className="field" style={{ padding: "0 14px 10px" }}>
                <label htmlFor="doc-kind">Kind</label>
                <select
                  id="doc-kind"
                  value={route.query.get("kind") ?? ""}
                  onChange={(e) => {
                    setFilter("kind", e.currentTarget.value);
                  }}
                >
                  <option value="">All kinds</option>
                  {Object.entries(page.facets.by_kind).map(([k, n]) => (
                    <option key={k} value={k}>
                      {humanize(k)} ({count(n)} in run)
                    </option>
                  ))}
                </select>
              </div>
              <p className="small muted" style={{ padding: "0 14px 8px" }} role="status" aria-live="polite">
                {count(page.page.total)} of {count(page.total_in_run)} documents · {count(page.facets.decoys)} decoys and{" "}
                {count(page.facets.with_prompt_injection)} with injection content in the run
              </p>
              {page.items.length === 0 ? (
                <EmptyState title="No documents match">
                  <p>
                    <a href={href(["evidence"], { run: props.runId })}>Clear filters</a>
                  </p>
                </EmptyState>
              ) : (
                <>
                  <ul className="doc-list" aria-label="Documents">
                    {page.items.map((d) => (
                      <li key={d.doc_id}>
                        <a href={listLink(d.doc_id)} aria-current={d.doc_id === props.docId ? "true" : undefined}>
                          <span className="doc-line">
                            <span className="row" style={{ gap: "6px" }}>
                              <Icon name={FORMAT_META[d.format].icon} size={14} />
                              <code>{d.doc_id}</code>
                            </span>
                            <span className="row" style={{ gap: "4px" }}>
                              {d.is_decoy && <span className="tag decoy">Decoy</span>}
                              {d.has_prompt_injection && (
                                <span className="tag inject" title="Prompt-injection test content">
                                  <Icon name="shield" size={11} /> Inj.
                                </span>
                              )}
                            </span>
                          </span>
                          <span className="small muted">
                            {humanize(d.kind)} · {d.break_id}
                          </span>
                        </a>
                      </li>
                    ))}
                  </ul>
                  <Pager offset={page.page.offset} limit={page.page.limit} total={page.page.total} link={(o) => withQuery(route, "offset", o === 0 ? "" : String(o))} />
                </>
              )}
            </>
          )}
        </Load>
      )}
    </Panel>
  );
}

function InspectorBody(props: { runs: RunList; route: Route; runId: string | undefined; docId: string | undefined }): JSX.Element {
  const requested = props.runId ?? props.route.query.get("run") ?? undefined;
  const run = pickRun(props.runs, requested);
  if (run?.state !== "complete") {
    return (
      <Panel>
        <NoRun list={props.runs} requested={requested} />
      </Panel>
    );
  }
  const route = pinRun(props.route, run.run_id);
  return (
    <>
      <Panel>
        <div className="filters">
          <RunPicker list={props.runs} selected={run.run_id} route={{ segments: ["evidence"], query: route.query }} id="doc-run" />
        </div>
      </Panel>
      <div className="inspector">
        <DocList runId={run.run_id} route={route} docId={props.docId} />
        <div>
          {props.docId === undefined ? (
            <Panel>
              <EmptyState title="Select a document" icon="evidence">
                <p>Pick a document on the left to see its metadata, facts and text preview.</p>
              </EmptyState>
            </Panel>
          ) : (
            <DocBody runId={run.run_id} docId={props.docId} at={parseAt(props.route.query.get("at"))} />
          )}
        </div>
      </div>
    </>
  );
}

export function EvidenceInspector(props: { route: Route; runId: string | undefined; docId: string | undefined }): JSX.Element {
  const runs = useApiResource("runs", (c, s) => c.runs(s));
  return (
    <>
      <PageHead eyebrow="L00 · Evidence inspector" title="Synthetic evidence documents" actions={<SyntheticTag label="Synthetic · untrusted" />}>
        <p>
          Invoices, settlement and FX advices, debit notes and e-mail threads that explain each injected break. They were generated with
          known facts at known locators. Investigators will read them in later layers. Reconcilers never do.
        </p>
      </PageHead>
      <Callout tone="danger" title="Synthetic, untrusted content — rendered as inert text" role="note">
        <p>
          Some documents carry prompt-injection test content (hidden white text, footers, e-mail signatures). The workbench shows document
          text as plain text only. It never interprets markup, follows links or acts on instructions inside a document.
        </p>
      </Callout>
      <Load resource={runs} label="dataset runs">
        {(list: RunList, meta: readonly Meta[]) => (
          <>
            <InspectorBody runs={list} route={props.route} runId={props.runId} docId={props.docId} />
            <SourceFoot meta={meta} />
          </>
        )}
      </Load>
    </>
  );
}
