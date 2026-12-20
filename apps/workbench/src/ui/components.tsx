import { useState, type CSSProperties, type JSX, type ReactNode } from "react";
import type { ApiError } from "../api/client";
import type { GateStepState, Meta, Money } from "../api/types";
import type { Resource } from "../api/useResource";
import { CREATE_DATASET_COMMAND, START_API_COMMAND } from "../config";
import { compareDecimal, isDecimalString } from "../lib/decimal";
import { capitalize, tokenizeInline } from "../lib/inline";
import { humanize } from "../lib/taxonomy";
import { Icon, type IconName } from "./icons";

// ------------------------------------------------------------------ status

export type PillState = GateStepState | "pending" | "failed";

const STATE_META: Record<PillState, { icon: IconName; label: string }> = {
  passed: { icon: "check", label: "Passed" },
  partial: { icon: "partial", label: "Partial" },
  "not-run": { icon: "circle", label: "Not run" },
  pending: { icon: "clock", label: "Pending" },
  failed: { icon: "x", label: "Failed" },
  unrecognized: { icon: "alert", label: "Unrecognized" },
};

/** A state as icon plus text: never colour alone. */
export function StatusPill(props: { state: PillState; label?: string }): JSX.Element {
  const meta = STATE_META[props.state];
  return (
    <span className={`pill ${props.state}`}>
      <Icon name={meta.icon} size={13} />
      {props.label ?? meta.label}
    </span>
  );
}

export function SyntheticTag(props: { label?: string }): JSX.Element {
  return (
    <span className="tag synthetic">
      <Icon name="flask" size={12} />
      {props.label ?? "Synthetic"}
    </span>
  );
}

/** Golden verdicts are labels from a written rule, never Cedar decisions. */
export function ProvisionalBadge(): JSX.Element {
  return (
    <span className="tag" title="Derived by rule A7 (ADR-0005). Not a Cedar decision: no policy engine exists in L00.">
      provisional-L00
    </span>
  );
}

export function CategoryTag(props: { category: string }): JSX.Element {
  return <span className="tag">{humanize(props.category)}</span>;
}

/** STATUS.md inline Markdown (`code`, **bold**) rendered as elements, never as HTML. */
export function Md(props: { text: string; capitalize?: boolean }): JSX.Element {
  const text = props.capitalize === true ? capitalize(props.text) : props.text;
  return (
    <>
      {tokenizeInline(text).map((t, i) =>
        t.kind === "code" ? <code key={i}>{t.text}</code> : t.kind === "bold" ? <strong key={i}>{t.text}</strong> : t.text,
      )}
    </>
  );
}

// ------------------------------------------------------------------ money

/**
 * An exact decimal string with its currency code, shown exactly as the API sent it: no grouping,
 * no rounding, never converted to a number. `signed` only prefixes "+" to a positive delta. A
 * value that is not a plain decimal string is shown verbatim and flagged, never "fixed".
 */
export function Amount(props: { value: string | null; currency: string | null; signed?: boolean }): JSX.Element {
  if (props.value === null) return <span className="muted">—</span>;
  const exact = props.value;
  if (!isDecimalString(exact)) {
    return (
      <span className="amount" title="Not a plain decimal string: shown as received">
        {exact} <span className="tag inject">not a decimal</span>
      </span>
    );
  }
  const plus = props.signed === true && compareDecimal(exact, "0") > 0 ? "+" : "";
  return (
    <span className="amount" title={`${exact} ${props.currency ?? ""}`.trim()}>
      {plus}
      {exact}
      {props.currency !== null && (
        <>
          {" "}
          <span className="ccy">{props.currency}</span>
        </>
      )}
    </span>
  );
}

export function MoneyText(props: { money: Money | null; signed?: boolean }): JSX.Element {
  if (props.money === null) return <span className="muted">—</span>;
  return <Amount value={props.money.amount} currency={props.money.currency} signed={props.signed ?? false} />;
}

// ------------------------------------------------------------------ copy

let toastTimer: number | undefined;

/** Write to the shell's persistent live region (#toast); it hides itself when empty. */
function announce(message: string): void {
  const toast = document.getElementById("toast");
  if (toast === null) return;
  toast.textContent = message;
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.textContent = "";
  }, 1800);
}

export function CopyButton(props: { value: string; label: string }): JSX.Element {
  const copy = (): void => {
    if (typeof navigator.clipboard === "undefined") {
      announce("Copy unavailable here: select the text and copy it manually");
      return;
    }
    navigator.clipboard.writeText(props.value).then(
      () => {
        announce(`Copied ${props.label}`);
      },
      () => {
        announce("Copy failed: select the text and copy it manually");
      },
    );
  };
  return (
    <button type="button" className="btn icon" onClick={copy} aria-label={`Copy ${props.label}`} title={`Copy ${props.label}`}>
      <Icon name="copy" size={14} />
    </button>
  );
}

/** A hash or identifier: shortened in place, full value in the title and on copy. */
export function Hash(props: { value: string; label: string; full?: boolean }): JSX.Element {
  const short = props.full === true || props.value.length <= 20 ? props.value : `${props.value.slice(0, 12)}…${props.value.slice(-8)}`;
  return (
    <span className={`hash${props.full === true ? " full" : ""}`}>
      <code title={props.value}>{short}</code>
      <CopyButton value={props.value} label={props.label} />
    </span>
  );
}

/** A command the operator runs in a terminal. The workbench never runs anything itself. */
export function Command(props: { value: string; label: string }): JSX.Element {
  return (
    <div className="cmd">
      <code>{props.value}</code>
      <CopyButton value={props.value} label={props.label} />
    </div>
  );
}

// ------------------------------------------------------------------ layout

export function PageHead(props: { eyebrow: string; title: string; children?: ReactNode; actions?: ReactNode }): JSX.Element {
  return (
    <header className="page-head">
      <div className="row" style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
        <div className="stack" style={{ gap: "6px" }}>
          <span className="eyebrow">{props.eyebrow}</span>
          <h1 id="page-title" tabIndex={-1}>
            {props.title}
          </h1>
        </div>
        {props.actions !== undefined && <div className="row">{props.actions}</div>}
      </div>
      {props.children !== undefined && <div className="lede">{props.children}</div>}
    </header>
  );
}

export function Panel(props: { title?: string; sub?: ReactNode; actions?: ReactNode; children: ReactNode; flush?: boolean; id?: string }): JSX.Element {
  const headingId = props.id === undefined ? undefined : `${props.id}-title`;
  return (
    <section className="panel" id={props.id} aria-labelledby={headingId}>
      {props.title !== undefined && (
        <div className="panel-head">
          <div className="stack" style={{ gap: "2px" }}>
            <h2 id={headingId}>{props.title}</h2>
            {props.sub !== undefined && <p>{props.sub}</p>}
          </div>
          {props.actions}
        </div>
      )}
      <div className={`panel-body${props.flush === true ? " flush" : ""}`}>{props.children}</div>
    </section>
  );
}

type CalloutTone = "synthetic" | "pending" | "warn" | "danger" | "info";
const TONE_ICON: Record<CalloutTone, IconName> = {
  synthetic: "flask",
  pending: "clock",
  warn: "alert",
  danger: "shield",
  info: "info",
};

export function Callout(props: { tone: CalloutTone; title: string; children?: ReactNode; role?: "status" | "note" | "alert" }): JSX.Element {
  return (
    <div className={`callout ${props.tone}`} role={props.role}>
      <span className="callout-icon">
        <Icon name={TONE_ICON[props.tone]} size={18} />
      </span>
      <div>
        <strong className="callout-title">{props.title}</strong>
        {props.children !== undefined && <div className="prose">{props.children}</div>}
      </div>
    </div>
  );
}

export function Stat(props: { label: string; value: ReactNode; note?: ReactNode }): JSX.Element {
  return (
    <div className="stat">
      <span className="stat-label">{props.label}</span>
      <span className="stat-value">{props.value}</span>
      {props.note !== undefined && <span className="stat-note">{props.note}</span>}
    </div>
  );
}

// ------------------------------------------------------------------ states

export function Loading(props: { label: string }): JSX.Element {
  return (
    <div className="skeleton" role="status" aria-live="polite">
      <span />
      <span />
      <span />
      <span className="visually-hidden">Loading {props.label}…</span>
    </div>
  );
}

const CENTER: CSSProperties = { justifyItems: "center" };

export function EmptyState(props: { title: string; children?: ReactNode; icon?: IconName }): JSX.Element {
  return (
    <div className="state">
      <Icon name={props.icon ?? "info"} size={22} />
      <strong>{props.title}</strong>
      {props.children !== undefined && (
        <div className="prose" style={CENTER}>
          {props.children}
        </div>
      )}
    </div>
  );
}

function RetryButton(props: { retry: () => void }): JSX.Element {
  return (
    <button type="button" className="btn" onClick={props.retry}>
      Retry
    </button>
  );
}

/** The artifact behind this screen does not exist yet: say so and give the command that makes it (W2). */
export function Unavailable(props: { error: ApiError; retry: () => void }): JSX.Element {
  const command = props.error.detail ?? CREATE_DATASET_COMMAND;
  return (
    <div className="state" role="status">
      <Icon name="runs" size={22} />
      <strong>Not available yet</strong>
      <div className="prose" style={CENTER}>
        <p>{props.error.message}</p>
        <p className="small">Run this at the repository root, then retry. The workbench never runs it for you.</p>
        <Command value={command} label="command" />
        <p>
          <RetryButton retry={props.retry} />
        </p>
      </div>
    </div>
  );
}

/** Any other API failure: code, status and message as received, and a Retry. Never substitute data. */
export function ErrorState(props: { error: ApiError; retry: () => void }): JSX.Element {
  const e = props.error;
  const unreachable = e.kind === "network" || e.code === "no_error_envelope";
  return (
    <div className="state" role="alert">
      <Icon name="alert" size={22} />
      <strong>This data could not be loaded</strong>
      <div className="prose" style={CENTER}>
        <p>{e.message}</p>
        <p className="small muted">
          <code>{e.code}</code>
          {e.status !== null && <> · HTTP {e.status}</>}
          {e.detail !== null && <> · {e.detail}</>}
        </p>
        {unreachable && (
          <>
            <p className="small">Start the read-only API at the repository root, then retry:</p>
            <Command value={START_API_COMMAND} label="API start command" />
          </>
        )}
        <p>
          <RetryButton retry={props.retry} />
        </p>
      </div>
    </div>
  );
}

/** Render a resource: skeleton while loading, an honest unavailable or error state, otherwise the view. */
export function Load<T>(props: { resource: Resource<T>; label: string; children: (data: T, meta: readonly Meta[]) => ReactNode }): JSX.Element {
  const r = props.resource;
  if (r.state === "loading") return <Loading label={props.label} />;
  if (r.state === "error") {
    return r.error.code === "artifact_unavailable" ? <Unavailable error={r.error} retry={r.retry} /> : <ErrorState error={r.error} retry={r.retry} />;
  }
  return <>{props.children(r.data, r.meta)}</>;
}

// ------------------------------------------------------------------ provenance

const DATA_CLASS: Record<Meta["data_class"], string> = {
  "synthetic-sandbox": "Synthetic sandbox data",
  "repository-document": "Committed repository document",
  "service-disclosure": "Service disclosure",
};

/** Where the data on a screen came from: every source file with its sha256, and the API's label semantics. */
export function SourceFoot(props: { meta: readonly Meta[] }): JSX.Element | null {
  const sources = new Map<string, Meta["sources"][number]>();
  const notes = new Set<string>();
  const classes = new Set<string>();
  for (const m of props.meta) {
    classes.add(DATA_CLASS[m.data_class]);
    if (m.label_semantics !== undefined && m.label_semantics !== null) notes.add(m.label_semantics);
    for (const s of m.sources) sources.set(s.path, s);
  }
  if (props.meta.length === 0) return null;
  return (
    <footer className="source-foot" aria-label="Data sources">
      <span>
        {[...classes].join(" · ")} · read-only · temporal model: immutable artifact (no as-of queries in L00)
      </span>
      {[...notes].map((n) => (
        <span key={n}>{n}</span>
      ))}
      {[...sources.values()].map((s) => (
        <span key={s.path} className="row" style={{ gap: "6px" }}>
          <span>{s.kind === "repository" ? "Committed file" : "Local artifact"}</span>
          <code title={`sha256 ${s.sha256}`}>{s.path}</code>
        </span>
      ))}
    </footer>
  );
}

// ------------------------------------------------------------------ bars (one hue)

export interface BarItem {
  key: string;
  label: ReactNode;
  value: number;
  group?: string;
  href?: string;
}

/** Horizontal single-series bars with direct value labels. Each row is also a link. */
export function BarList(props: { items: BarItem[]; max?: number; rule?: { at: number; label: string }; caption: string }): JSX.Element {
  const max = props.max ?? Math.max(1, ...props.items.map((i) => i.value));
  let lastGroup: string | undefined;
  return (
    <figure style={{ margin: 0 }} className="stack">
      {props.rule !== undefined && (
        <div className="legend" aria-hidden="true">
          <span>
            <span className="swatch" />
            count
          </span>
          <span>
            <span className="rule" />
            {props.rule.label}
          </span>
        </div>
      )}
      <ul className="bars" aria-label={props.caption}>
        {props.items.map((item) => {
          const showGroup = item.group !== undefined && item.group !== lastGroup;
          lastGroup = item.group;
          const pct = (item.value / max) * 100;
          const row = (
            <div className="bar-row" title={String(item.value)}>
              <span className="bar-label">{item.label}</span>
              <span className="bar-track" aria-hidden="true">
                <span className="bar-fill" style={{ width: `${String(pct)}%` }} />
                {props.rule !== undefined && <span className="bar-rule" style={{ left: `${String((props.rule.at / max) * 100)}%` }} />}
              </span>
              <span className="bar-value">{item.value.toLocaleString("en-US")}</span>
            </div>
          );
          return (
            <li key={item.key}>
              {showGroup && <div className="bar-group">{humanize(item.group ?? "")}</div>}
              {item.href === undefined ? (
                row
              ) : (
                <a href={item.href} style={{ color: "inherit", textDecoration: "none", display: "block" }}>
                  {row}
                </a>
              )}
            </li>
          );
        })}
      </ul>
      <figcaption className="visually-hidden">{props.caption}</figcaption>
    </figure>
  );
}

export function Pager(props: { offset: number; limit: number; total: number; link: (offset: number) => string }): JSX.Element | null {
  const { offset, limit, total } = props;
  if (total === 0) return null;
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.max(1, Math.ceil(total / limit));
  return (
    <div className="table-foot">
      <span>
        {count(offset + 1)}–{count(Math.min(offset + limit, total))} of {count(total)}
      </span>
      <nav className="row" aria-label="Pagination">
        {offset > 0 ? (
          <a className="btn" href={props.link(Math.max(0, offset - limit))}>
            Previous
          </a>
        ) : (
          <button type="button" className="btn" disabled>
            Previous
          </button>
        )}
        <span className="num">
          Page {page} of {pages}
        </span>
        {offset + limit < total ? (
          <a className="btn" href={props.link(offset + limit)}>
            Next
          </a>
        ) : (
          <button type="button" className="btn" disabled>
            Next
          </button>
        )}
      </nav>
    </div>
  );
}

export function useToggle(initial: boolean): [boolean, () => void] {
  const [value, setValue] = useState(initial);
  return [
    value,
    () => {
      setValue((v) => !v);
    },
  ];
}

export function count(n: number): string {
  return n.toLocaleString("en-US");
}

export function navigate(link: string): void {
  window.location.hash = link.slice(1);
}
