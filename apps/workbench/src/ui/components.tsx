import type { ComponentChildren, JSX } from "preact";
import { useState } from "preact/hooks";
import type { Provenance, StepState } from "../data/types";
import { formatDecimal } from "../lib/decimal";
import { capitalize, tokenizeInline } from "../lib/inline";
import { humanize } from "../lib/taxonomy";
import { Icon, type IconName } from "./icons";
import type { Resource } from "./resource";

// ------------------------------------------------------------------ status

const STATE_META: Record<StepState | "failed", { icon: IconName; label: string }> = {
  passed: { icon: "check", label: "Passed" },
  partial: { icon: "partial", label: "Partial" },
  "not-run": { icon: "circle", label: "Not run" },
  pending: { icon: "clock", label: "Pending" },
  failed: { icon: "x", label: "Failed" },
};

export function StatusPill(props: { state: StepState | "failed"; label?: string }): JSX.Element {
  const meta = STATE_META[props.state];
  return (
    <span class={`pill ${props.state}`}>
      <Icon name={meta.icon} size={13} />
      {props.label ?? meta.label}
    </span>
  );
}

export function SyntheticTag(props: { label?: string }): JSX.Element {
  return (
    <span class="tag synthetic">
      <Icon name="flask" size={12} />
      {props.label ?? "Synthetic"}
    </span>
  );
}

export function CategoryTag(props: { category: string }): JSX.Element {
  return <span class="tag">{humanize(props.category)}</span>;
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

/** An exact decimal string with its currency code. Never converted to a float. */
export function Amount(props: { value: string | null; currency: string | null; signed?: boolean }): JSX.Element {
  if (props.value === null) return <span class="muted">—</span>;
  const text = formatDecimal(props.value, { signed: props.signed ?? false });
  return (
    <span class="amount" title={`${props.value} ${props.currency ?? ""}`.trim()}>
      {text}
      {props.currency !== null && <span class="ccy">{props.currency}</span>}
    </span>
  );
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
    <button type="button" class="btn icon" onClick={copy} aria-label={`Copy ${props.label}`} title={`Copy ${props.label}`}>
      <Icon name="copy" size={14} />
    </button>
  );
}

/** A hash or identifier: shortened in place, full value in the title and on copy. */
export function Hash(props: { value: string; label: string; full?: boolean }): JSX.Element {
  const short = props.full === true || props.value.length <= 20 ? props.value : `${props.value.slice(0, 12)}…${props.value.slice(-8)}`;
  return (
    <span class={`hash${props.full === true ? " full" : ""}`}>
      <code title={props.value}>{short}</code>
      <CopyButton value={props.value} label={props.label} />
    </span>
  );
}

// ------------------------------------------------------------------ layout

export function PageHead(props: { eyebrow: string; title: string; children?: ComponentChildren; actions?: ComponentChildren }): JSX.Element {
  return (
    <header class="page-head">
      <div class="row" style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
        <div class="stack" style={{ gap: "6px" }}>
          <span class="eyebrow">{props.eyebrow}</span>
          <h1 id="page-title" tabIndex={-1}>{props.title}</h1>
        </div>
        {props.actions !== undefined && <div class="row">{props.actions}</div>}
      </div>
      {props.children !== undefined && <div class="lede">{props.children}</div>}
    </header>
  );
}

export function Panel(props: { title?: string; sub?: ComponentChildren; actions?: ComponentChildren; children: ComponentChildren; flush?: boolean; id?: string }): JSX.Element {
  const headingId = props.id === undefined ? undefined : `${props.id}-title`;
  return (
    <section class="panel" id={props.id} aria-labelledby={headingId}>
      {props.title !== undefined && (
        <div class="panel-head">
          <div class="stack" style={{ gap: "2px" }}>
            <h2 id={headingId}>{props.title}</h2>
            {props.sub !== undefined && <p>{props.sub}</p>}
          </div>
          {props.actions}
        </div>
      )}
      <div class={`panel-body${props.flush === true ? " flush" : ""}`}>{props.children}</div>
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

export function Callout(props: { tone: CalloutTone; title: string; children?: ComponentChildren; role?: "status" | "note" | "alert" }): JSX.Element {
  return (
    <div class={`callout ${props.tone}`} role={props.role}>
      <span class="callout-icon">
        <Icon name={TONE_ICON[props.tone]} size={18} />
      </span>
      <div>
        <strong class="callout-title">{props.title}</strong>
        {props.children !== undefined && <div class="prose">{props.children}</div>}
      </div>
    </div>
  );
}

export function Stat(props: { label: string; value: ComponentChildren; note?: ComponentChildren }): JSX.Element {
  return (
    <div class="stat">
      <span class="stat-label">{props.label}</span>
      <span class="stat-value">{props.value}</span>
      {props.note !== undefined && <span class="stat-note">{props.note}</span>}
    </div>
  );
}

// ------------------------------------------------------------------ states

export function Loading(props: { label: string }): JSX.Element {
  return (
    <div class="skeleton" role="status" aria-live="polite">
      <span />
      <span />
      <span />
      <span class="visually-hidden">Loading {props.label}…</span>
    </div>
  );
}

export function EmptyState(props: { title: string; children?: ComponentChildren; icon?: IconName }): JSX.Element {
  return (
    <div class="state">
      <Icon name={props.icon ?? "info"} size={22} />
      <strong>{props.title}</strong>
      {props.children !== undefined && <div class="prose" style={{ justifyItems: "center" }}>{props.children}</div>}
    </div>
  );
}

export function ErrorState(props: { error: string }): JSX.Element {
  return (
    <div class="state" role="alert">
      <Icon name="alert" size={22} />
      <strong>This data could not be loaded</strong>
      <p>{props.error}</p>
      <p class="small">
        Fixtures are produced by <code>scripts/extract_fixtures.py</code>. Re-run it from the repository root, then reload.
      </p>
    </div>
  );
}

/** Render a resource: skeleton while loading, an explicit error, otherwise the view. */
export function Load<T>(props: { resource: Resource<T>; label: string; children: (data: T) => ComponentChildren }): JSX.Element {
  const r = props.resource;
  if (r.state === "loading") return <Loading label={props.label} />;
  if (r.state === "error") return <ErrorState error={r.error} />;
  return <>{props.children(r.data)}</>;
}

/** No dataset snapshot: say exactly why and how to produce one. */
export function NoSnapshot(): JSX.Element {
  return (
    <EmptyState title="No dataset snapshot is bundled" icon="runs">
      <p>
        This view reads a snapshot of the locally generated seed-42 dataset. Datasets are never committed (<code>out/</code> is
        git-ignored). Generate it and refresh the fixtures:
      </p>
      <pre class="code" style={{ textAlign: "left" }}>
        uv run lp-chaos generate --seed 42 --rows 100000{"\n"}uv run --frozen python apps/workbench/scripts/extract_fixtures.py
      </pre>
    </EmptyState>
  );
}

// ------------------------------------------------------------------ provenance

export function SourceFoot(props: { provenance: Provenance | undefined }): JSX.Element | null {
  if (props.provenance === undefined) return null;
  return (
    <div class="source-foot">
      {props.provenance.sources.map((s) => (
        <span key={s.path} class="row" style={{ gap: "6px" }}>
          <span>{s.kind === "repository" ? "Committed file" : "Local artifact snapshot"}</span>
          <code title={`sha256 ${s.sha256}`}>{s.path}</code>
        </span>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ bars (one hue)

export interface BarItem {
  key: string;
  label: ComponentChildren;
  value: number;
  group?: string;
  href?: string;
}

/** Horizontal single-series bars with direct value labels. Each row is also a link. */
export function BarList(props: { items: BarItem[]; max?: number; rule?: { at: number; label: string }; caption: string }): JSX.Element {
  const max = props.max ?? Math.max(1, ...props.items.map((i) => i.value));
  let lastGroup: string | undefined;
  return (
    <figure style={{ margin: 0 }} class="stack">
      {props.rule !== undefined && (
        <div class="legend" aria-hidden="true">
          <span>
            <span class="swatch" />
            count
          </span>
          <span>
            <span class="rule" />
            {props.rule.label}
          </span>
        </div>
      )}
      <ul class="bars" aria-label={props.caption}>
        {props.items.map((item) => {
          const showGroup = item.group !== undefined && item.group !== lastGroup;
          lastGroup = item.group;
          const pct = (item.value / max) * 100;
          const row = (
            <div class="bar-row" title={String(item.value)}>
              <span class="bar-label">{item.label}</span>
              <span class="bar-track" aria-hidden="true">
                <span class="bar-fill" style={{ width: `${String(pct)}%` }} />
                {props.rule !== undefined && <span class="bar-rule" style={{ left: `${String((props.rule.at / max) * 100)}%` }} />}
              </span>
              <span class="bar-value">{item.value.toLocaleString("en-US")}</span>
            </div>
          );
          return (
            <li key={item.key}>
              {showGroup && <div class="bar-group">{humanize(item.group ?? "")}</div>}
              {item.href === undefined ? row : (
                <a href={item.href} style={{ color: "inherit", textDecoration: "none", display: "block" }}>
                  {row}
                </a>
              )}
            </li>
          );
        })}
      </ul>
      <figcaption class="visually-hidden">{props.caption}</figcaption>
    </figure>
  );
}

export function useToggle(initial: boolean): [boolean, () => void] {
  const [value, setValue] = useState(initial);
  return [value, () => { setValue((v) => !v); }];
}

export function count(n: number): string {
  return n.toLocaleString("en-US");
}
