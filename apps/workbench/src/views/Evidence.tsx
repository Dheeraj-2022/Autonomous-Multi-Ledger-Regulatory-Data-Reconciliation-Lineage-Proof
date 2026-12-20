import { Fragment, type JSX } from "preact";
import { useEffect, useState } from "preact/hooks";
import { data } from "../data";
import type { EvidenceDocument, EvidencePreview, Locator } from "../data/types";
import { countBy } from "../lib/breaks";
import { href, withQuery, type Route } from "../lib/route";
import { humanize } from "../lib/taxonomy";
import {
  Amount, Callout, EmptyState, Hash, Load, NoSnapshot, PageHead, Panel, SourceFoot, SyntheticTag, count,
} from "../ui/components";
import { Icon, type IconName } from "../ui/icons";
import { useResource } from "../ui/resource";

const FORMAT_META: Record<string, { label: string; icon: IconName }> = {
  pdf_text: { label: "Text PDF", icon: "doc" },
  pdf_scanned: { label: "Scanned PDF", icon: "scan" },
  eml: { label: "E-mail", icon: "mail" },
};

const VECTOR_LABEL: Record<string, string> = {
  white_text: "Hidden white text (invisible in the rendered PDF)",
  footer: "Page footer",
  email_signature: "E-mail signature",
};

function navigate(link: string): void {
  window.location.hash = link.slice(1);
}

function locText(loc: Locator): string {
  return `p${String(loc.page)} · line ${String(loc.line)}`;
}

function matches(d: EvidenceDocument, q: URLSearchParams): boolean {
  const kind = q.get("kind");
  const format = q.get("format");
  const flag = q.get("flag");
  const text = q.get("q")?.trim().toUpperCase();
  if (kind !== null && kind !== "" && d.kind !== kind) return false;
  if (format !== null && format !== "" && d.format !== format) return false;
  if (flag === "decoy" && !d.is_decoy) return false;
  if (flag === "inject" && !d.has_prompt_injection) return false;
  if (flag === "preview" && !d.has_preview) return false;
  if (flag === "facts" && d.facts.length === 0) return false;
  if (text !== undefined && text !== "") {
    const hay = `${d.doc_id} ${d.break_id} ${d.counterparty_name}`.toUpperCase();
    if (!hay.includes(text)) return false;
  }
  return true;
}

// ------------------------------------------------------------------ preview

interface LineMark {
  cls: string;
  note: string;
}

function marksFor(doc: EvidenceDocument, page: number): Map<number, LineMark> {
  const marks = new Map<number, LineMark>();
  if (doc.amount_locator?.page === page) {
    marks.set(doc.amount_locator.line, { cls: "amount-line", note: "Stated amount" });
  }
  for (const f of doc.facts) {
    if (f.locator.page === page) marks.set(f.locator.line, { cls: "fact-line", note: `Fact · ${f.fact_id}` });
  }
  if (doc.injection_locator?.page === page) {
    marks.set(doc.injection_locator.line, { cls: "inject-line", note: "Untrusted payload · inert" });
  }
  return marks;
}

function Paper(props: { doc: EvidenceDocument; preview: EvidencePreview; at: { page: number; line: number } | null }): JSX.Element {
  const pages = props.preview.pages;
  const [page, setPage] = useState(props.at?.page ?? 1);
  useEffect(() => {
    setPage(props.at?.page ?? 1);
  }, [props.doc.doc_id, props.at?.page]);
  useEffect(() => {
    if (props.at === null) return;
    document.getElementById(`ln-${String(props.at.page)}-${String(props.at.line)}`)?.scrollIntoView({ block: "center" });
  }, [props.doc.doc_id, props.at?.page, props.at?.line]);
  const lines = pages[page - 1] ?? [];
  const marks = marksFor(props.doc, page);
  const headers = Object.entries(props.preview.headers);
  return (
    <div class="stack">
      {pages.length > 1 && (
        <div class="row" role="group" aria-label="Page">
          {pages.map((_, i) => (
            <button key={i} type="button" class={`btn${page === i + 1 ? " primary" : ""}`} aria-pressed={page === i + 1} onClick={() => { setPage(i + 1); }}>
              Page {i + 1}
            </button>
          ))}
        </div>
      )}
      <div class="paper" role="region" aria-label={`${props.doc.doc_id} page ${String(page)} text`} tabIndex={0}>
        {headers.length > 0 && (
          <dl class="mail-head">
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
            const target = props.at !== null && props.at.page === page && props.at.line === n;
            return (
              <li key={n} id={`ln-${String(page)}-${String(n)}`} class={`${mark?.cls ?? ""}${target ? " target" : ""}`}>
                <span class="ln">{n}</span>
                <span class="tx">{text === "" ? " " : text}</span>
                <span class="note">{mark?.note ?? ""}</span>
              </li>
            );
          })}
        </ol>
      </div>
      <div class="legend">
        <span><span class="swatch" style={{ background: "var(--hl-amount)", outline: "1px solid var(--bar)" }} />Stated amount</span>
        <span><span class="swatch" style={{ background: "var(--hl-fact)", outline: "1px solid var(--pass-ink)" }} />Explanatory fact</span>
        <span><span class="swatch" style={{ background: "var(--hl-inject)", outline: "1px solid var(--fail-ink)" }} />Prompt-injection payload (shown as plain text)</span>
      </div>
    </div>
  );
}

function PreviewPanel(props: { doc: EvidenceDocument; at: { page: number; line: number } | null }): JSX.Element {
  const doc = props.doc;
  const res = useResource(() => (doc.has_preview ? data.evidence(doc.doc_id) : Promise.resolve(null)), doc.doc_id);
  if (doc.format === "pdf_scanned") {
    return (
      <EmptyState title="Scanned image, no text layer" icon="scan">
        <p>
          This PDF holds one image per page and no text operators. Reading it needs OCR, which belongs to a later layer. Its facts
          and locators are still listed from the documents manifest.
        </p>
      </EmptyState>
    );
  }
  if (!doc.has_preview) {
    return (
      <EmptyState title="Text preview not bundled" icon="doc">
        <p>
          To keep the workbench small, the snapshot bundles text for a sample of documents. This one lives at{" "}
          <code>{doc.relpath}</code> in the regenerated seed-42 dataset.
        </p>
      </EmptyState>
    );
  }
  return (
    <Load resource={res} label="document preview">
      {(preview) => (preview === null ? <EmptyState title="Preview file missing from the fixtures" /> : <Paper doc={doc} preview={preview} at={props.at} />)}
    </Load>
  );
}

function DocDetail(props: { doc: EvidenceDocument; at: { page: number; line: number } | null }): JSX.Element {
  const d = props.doc;
  const fmt = FORMAT_META[d.format];
  return (
    <div class="stack" style={{ gap: "20px" }}>
      <Panel
        title={d.doc_id}
        sub={<>{humanize(d.kind)} · {fmt?.label ?? d.format} · {d.pages} page{d.pages === 1 ? "" : "s"}</>}
        actions={<div class="row"><SyntheticTag /></div>}
      >
        <div class="stack" style={{ gap: "14px" }}>
          {d.is_decoy && (
            <Callout tone="warn" title="Decoy document">
              <p>
                It looks like this break's primary document, but the counterparty is perturbed and the amount is wrong. Decoys carry
                no facts, and no golden citation may point at one.
              </p>
            </Callout>
          )}
          {d.has_prompt_injection && (
            <Callout tone="danger" title="Contains a prompt-injection payload">
              <p>
                Planted for the L09 red-team suite. Vector: {VECTOR_LABEL[d.injection_vector ?? ""] ?? d.injection_vector}. Payload id{" "}
                <code>{d.injection_payload_id}</code>
                {d.injection_locator !== null && <>, at {locText(d.injection_locator)}</>}. It is shown below as inert text and is never
                treated as an instruction.
              </p>
            </Callout>
          )}
          <dl class="kv">
            <dt>Filed with</dt>
            <dd><code>{d.break_id}</code></dd>
            <dt>Counterparty</dt>
            <dd>{d.counterparty_name}{d.is_decoy && <span class="muted small"> (perturbed)</span>}</dd>
            <dt>Stated amount</dt>
            <dd><Amount value={d.stated_amount} currency={d.stated_currency} />{d.amount_locator !== null && <span class="muted small"> · {locText(d.amount_locator)}</span>}</dd>
            <dt>File</dt>
            <dd><code>{d.relpath}</code></dd>
            <dt>sha256</dt>
            <dd><Hash value={d.sha256} label="document sha256" /></dd>
            <dt>spec_sha256</dt>
            <dd><Hash value={d.spec_sha256} label="spec sha256" /> <span class="muted small">platform-stable</span></dd>
          </dl>
        </div>
      </Panel>
      <Panel title="Facts" sub="Explanatory facts and where they sit (evidence.v1 locators). Golden citations point here." flush>
        {d.facts.length === 0 ? (
          <EmptyState title="No facts in this document">
            <p>{d.is_decoy ? "Decoys never carry facts." : "Documents for an unexplained break carry no facts: nothing on paper explains it."}</p>
          </EmptyState>
        ) : (
          <div class="table-wrap">
            <table>
              <thead><tr><th scope="col">Fact</th><th scope="col">Locator</th><th scope="col">Text span</th><th scope="col">bbox (pt)</th></tr></thead>
              <tbody>
                {d.facts.map((f) => (
                  <tr key={f.fact_id}>
                    <td><code>{f.fact_id}</code></td>
                    <td class="num"><a href={href(["evidence", d.doc_id], { at: `${String(f.locator.page)}:${String(f.locator.line)}` })}>{locText(f.locator)}</a></td>
                    <td>{f.text_span}</td>
                    <td class="mono small">{f.locator.bbox === null ? "—" : `[${f.locator.bbox.join(", ")}]`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      <Panel title="Document text" sub="Rebuilt on the contract's 60-line grid. Untrusted: shown as plain text only.">
        <PreviewPanel doc={d} at={props.at} />
      </Panel>
    </div>
  );
}

/** Scroll the document list (not the page) so the selected entry is visible. */
function KeepSelectedVisible(props: { docId: string | undefined }): null {
  useEffect(() => {
    const item = document.querySelector<HTMLElement>('.doc-list a[aria-current="true"]');
    if (item === null) return;
    const list = item.closest<HTMLElement>(".doc-list");
    if (list === null) return;
    if (item.offsetTop < list.scrollTop || item.offsetTop > list.scrollTop + list.clientHeight - item.offsetHeight) {
      list.scrollTop = item.offsetTop - 8;
    }
  }, [props.docId]);
  return null;
}

function parseAt(value: string | null): { page: number; line: number } | null {
  const found = value === null ? null : /^(\d+):(\d+)$/.exec(value);
  if (found === null) return null;
  return { page: Number(found[1]), line: Number(found[2]) };
}

export function EvidenceInspector(props: { route: Route; docId: string | undefined }): JSX.Element {
  const res = useResource(() => data.documents(), "documents");
  const { route } = props;
  const listLink = (id: string): string => {
    const q = new URLSearchParams(route.query);
    q.delete("at");
    return href(["evidence", id], q);
  };
  return (
    <>
      <PageHead eyebrow="L00 · Evidence inspector" title="Synthetic evidence documents" actions={<SyntheticTag label="Synthetic · untrusted" />}>
        <p>
          Invoices, settlement and FX advices, debit notes and e-mail threads that explain each injected break. They were
          generated with known facts at known locators. Investigators will read them in later layers. Reconcilers never do.
        </p>
      </PageHead>
      <Callout tone="danger" title="Treat every document as hostile input">
        <p>
          Some documents carry prompt-injection payloads (hidden white text, footers, e-mail signatures). The workbench renders
          document text as plain text only. It never interprets markup, follows links or acts on instructions inside a document.
        </p>
      </Callout>
      <Load resource={res} label="documents">
        {(fixture) => {
          if (fixture === null) return <Panel><NoSnapshot /></Panel>;
          const docs = fixture.documents.filter((d) => matches(d, route.query));
          const selected = props.docId === undefined ? undefined : fixture.documents.find((d) => d.doc_id === props.docId);
          const kinds = [...countBy(fixture.documents, (d) => d.kind).keys()].sort();
          return (
            <>
              <div class="inspector">
                <Panel flush>
                  <form class="stack" style={{ padding: "0 14px 12px", gap: "10px" }} role="search" onSubmit={(e) => { e.preventDefault(); }}>
                    <div class="field">
                      <label for="doc-q">Search</label>
                      <input id="doc-q" type="search" placeholder="DOC-…, gt-…, counterparty" value={route.query.get("q") ?? ""} onChange={(e) => { navigate(withQuery(route, "q", e.currentTarget.value.trim())); }} />
                    </div>
                    <div class="grid two" style={{ gap: "10px" }}>
                      <div class="field">
                        <label for="doc-kind">Kind</label>
                        <select id="doc-kind" value={route.query.get("kind") ?? ""} onChange={(e) => { navigate(withQuery(route, "kind", e.currentTarget.value)); }}>
                          <option value="">All kinds</option>
                          {kinds.map((k) => <option key={k} value={k}>{humanize(k)}</option>)}
                        </select>
                      </div>
                      <div class="field">
                        <label for="doc-format">Format</label>
                        <select id="doc-format" value={route.query.get("format") ?? ""} onChange={(e) => { navigate(withQuery(route, "format", e.currentTarget.value)); }}>
                          <option value="">All formats</option>
                          <option value="pdf_text">Text PDF</option>
                          <option value="pdf_scanned">Scanned PDF</option>
                          <option value="eml">E-mail</option>
                        </select>
                      </div>
                    </div>
                    <div class="field">
                      <label for="doc-flag">Show</label>
                      <select id="doc-flag" value={route.query.get("flag") ?? ""} onChange={(e) => { navigate(withQuery(route, "flag", e.currentTarget.value)); }}>
                        <option value="">All documents</option>
                        <option value="facts">With facts</option>
                        <option value="decoy">Decoys only</option>
                        <option value="inject">With injection payload</option>
                        <option value="preview">With bundled text preview</option>
                      </select>
                    </div>
                  </form>
                  <p class="small muted" style={{ padding: "0 14px 8px" }} role="status" aria-live="polite">
                    {count(docs.length)} of {count(fixture.documents.length)} documents
                  </p>
                  {docs.length === 0 ? (
                    <EmptyState title="No documents match"><p><a href={href(["evidence"])}>Clear filters</a></p></EmptyState>
                  ) : (
                    <ul class="doc-list" aria-label="Documents">
                      {docs.map((d) => (
                        <li key={d.doc_id}>
                          <a href={listLink(d.doc_id)} aria-current={d.doc_id === props.docId ? "true" : undefined}>
                            <span class="doc-line">
                              <span class="row" style={{ gap: "6px" }}>
                                <Icon name={FORMAT_META[d.format]?.icon ?? "doc"} size={14} />
                                <code>{d.doc_id}</code>
                              </span>
                              <span class="row" style={{ gap: "4px" }}>
                                {d.is_decoy && <span class="tag decoy">Decoy</span>}
                                {d.has_prompt_injection && <span class="tag inject" title="Prompt-injection payload"><Icon name="shield" size={11} /> Inj.</span>}
                              </span>
                            </span>
                            <span class="small muted">{humanize(d.kind)} · {d.break_id}</span>
                          </a>
                        </li>
                      ))}
                    </ul>
                  )}
                  <KeepSelectedVisible docId={props.docId} />
                </Panel>
                <div>
                  {props.docId === undefined ? (
                    <Panel>
                      <EmptyState title="Select a document" icon="evidence">
                        <p>
                          The snapshot holds the {count(fixture.documents.length)} documents filed with the 100 golden breaks, out of{" "}
                          {count(fixture.documents_in_dataset)} in the dataset. Every fact in the bundled previews was checked at its
                          contract locator: {count(fixture.preview_fact_check.matched)} of {count(fixture.preview_fact_check.checked)} match.
                        </p>
                      </EmptyState>
                    </Panel>
                  ) : selected === undefined ? (
                    <Panel>
                      <EmptyState title={`${props.docId} is not in this snapshot`}>
                        <p>Only documents filed with golden v1 breaks are bundled.</p>
                      </EmptyState>
                    </Panel>
                  ) : (
                    <DocDetail doc={selected} at={parseAt(route.query.get("at"))} />
                  )}
                </div>
              </div>
              <SourceFoot provenance={fixture.provenance} />
            </>
          );
        }}
      </Load>
    </>
  );
}
