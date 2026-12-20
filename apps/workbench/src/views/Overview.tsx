import type { JSX } from "preact";
import { data } from "../data";
import type { GateStepStatus, RunFixture, StatusFixture } from "../data/types";
import { href } from "../lib/route";
import { CATEGORIES, SUBTYPES, humanize } from "../lib/taxonomy";
import { BarList, Callout, Hash, Load, Md, NoSnapshot, PageHead, Panel, SourceFoot, Stat, StatusPill, count } from "../ui/components";
import { Icon } from "../ui/icons";
import { all, useResource } from "../ui/resource";

export function GateTrack(props: { steps: GateStepStatus[] }): JSX.Element {
  return (
    <ol class="gate-track" aria-label="L00 exit gate steps">
      {props.steps.map((s) => (
        <li key={s.index}>
          <a class={`gate-cell ${s.state}`} href={href(["gate"], { step: String(s.index) })}>
            <span class="bar" aria-hidden="true" />
            <span class="step-index">Step {s.index}</span>
            <span class="step-name">{s.name}</span>
            <StatusPill state={s.state} />
          </a>
        </li>
      ))}
    </ol>
  );
}

export function stepTally(steps: GateStepStatus[]): string {
  const n = (state: GateStepStatus["state"]): number => steps.filter((s) => s.state === state).length;
  const parts = [`${String(n("passed"))} passed`, `${String(n("partial"))} partial`, `${String(n("not-run"))} not run`];
  if (n("pending") > 0) parts.push(`${String(n("pending"))} pending`);
  return parts.join(" · ");
}

function DatasetIdentity(props: { run: RunFixture }): JSX.Element {
  const r = props.run.run;
  const matches = r.dataset_sha256 === props.run.golden_source_dataset_sha256;
  return (
    <Panel
      title="Dataset identity"
      sub="The deterministic seed-42 dataset that the golden set was built from."
      actions={<a class="btn" href={href(["runs", "seed-42-rows-100000"])}>Open run <Icon name="arrow" size={14} /></a>}
    >
      <dl class="kv">
        <dt>Seed · rows</dt>
        <dd class="num">{r.seed} · {count(r.rows)} gateway rows</dd>
        <dt>Evidence</dt>
        <dd>{r.evidence ? "Rendered (--evidence all)" : "Not rendered (--evidence none)"}</dd>
        <dt>Generator</dt>
        <dd><code>{r.generator.package} {r.generator.version}</code></dd>
        <dt>Generator config</dt>
        <dd><code>{r.configs.generator.id} v{r.configs.generator.version}</code> · <Hash value={r.configs.generator.sha256} label="generator config sha256" /></dd>
        <dt>Tolerances</dt>
        <dd><code>{r.configs.tolerances.id} v{r.configs.tolerances.version}</code> · <Hash value={r.configs.tolerances.sha256} label="tolerances sha256" /></dd>
        <dt>dataset_sha256</dt>
        <dd><Hash value={r.dataset_sha256} label="dataset_sha256" /></dd>
        <dt>Golden v1 source</dt>
        <dd>
          {matches ? (
            <span class="row" style={{ gap: "6px" }}><StatusPill state="passed" label="Same dataset_sha256" /><span class="small muted">string match with source_run.json</span></span>
          ) : (
            <StatusPill state="failed" label="dataset_sha256 differs from source_run.json" />
          )}
        </dd>
      </dl>
    </Panel>
  );
}

function BreakSummary(props: { run: RunFixture }): JSX.Element {
  const s = props.run.summary;
  const items = CATEGORIES.map((c) => ({
    key: c,
    label: humanize(c),
    value: SUBTYPES.filter((t) => t.category === c).reduce((n, t) => n + (s.per_subtype[t.id] ?? 0), 0),
    href: href(["breaks"], { category: c }),
  }));
  return (
    <Panel title="Injected break events" sub="Generator ground truth (manifest/summary.json): labels for testing, not detected breaks.">
      <div class="stack" style={{ gap: "16px" }}>
        <div class="stats">
          <Stat label="Break events" value={count(s.break_events)} note={`event rate ${s.event_rate}`} />
          <Stat label="Gateway rows touched" value={count(s.gateway_rows_touched)} note={`of ${count(s.gateway_rows)} (${s.rows_touched_rate})`} />
          <Stat label="Batches broken" value={`${count(s.batches_broken)} / ${count(s.batches_total)}`} note={`fraction ${s.broken_batch_fraction}`} />
        </div>
        <BarList items={items} caption="Break events per category" />
      </div>
    </Panel>
  );
}

function Scope(): JSX.Element {
  return (
    <Panel title="What L00 is and is not">
      <div class="grid two">
        <div class="prose">
          <h3 style={{ color: "var(--ink)" }}>Built in this layer</h3>
          <ul>
            <li><strong>Chaos generator</strong> (<code>lp-chaos</code>): gateway, bank (MT940 + CSV) and ERP GL ledgers with 12 labelled break sub-types and synthetic evidence.</li>
            <li><strong>Independent oracle</strong> (<code>lp-oracle</code>) that finds breaks from the structured ledgers only, plus <code>lp-verify</code> to compare it with the manifest.</li>
            <li><strong>Golden set v1</strong>: 100 labelled breaks with citations and provisional verdicts.</li>
            <li><strong>Exit gate</strong> (<code>make gate-L00</code>), local stack and CI definitions.</li>
          </ul>
        </div>
        <div class="prose">
          <h3 style={{ color: "var(--ink)" }}>Not available yet</h3>
          <ul>
            <li>Ingestion and the bi-temporal canonical store (L01).</li>
            <li>A reconciliation API, matcher engine and investigation agents.</li>
            <li>Cedar policy decisions, human approvals and ledger write-back.</li>
            <li>The per-tenant audit hash chain and its signed daily anchor.</li>
          </ul>
          <p class="small">This workbench reads static snapshots. It runs nothing and writes nothing.</p>
        </div>
      </div>
    </Panel>
  );
}

function GateSummary(props: { status: StatusFixture }): JSX.Element {
  const st = props.status;
  return (
    <Panel
      title="L00 exit gate"
      sub={`${stepTally(st.steps)}. Source: docs/STATUS.md.`}
      actions={<a class="btn" href={href(["gate"])}>Gate evidence <Icon name="arrow" size={14} /></a>}
    >
      <div class="stack" style={{ gap: "14px" }}>
        <GateTrack steps={st.steps} />
        {st.to_close !== null && (
          <Callout tone="pending" title="What remains to close L00">
            <p><Md text={st.to_close} capitalize /></p>
          </Callout>
        )}
      </div>
    </Panel>
  );
}

export function Overview(): JSX.Element {
  const status = useResource(() => data.status(), "status");
  const run = useResource(() => data.run(), "run");
  const both = all(status, run);
  return (
    <>
      <PageHead eyebrow="L00 · Overview" title="Foundation & golden sandbox">
        <p>
          L00 lays the ground every later layer depends on. A deterministic generator produces three synthetic ledgers with
          known, labelled breaks. An independent oracle must find exactly those breaks from the ledgers alone, and a versioned
          golden set records the answers a correct system gives.
        </p>
      </PageHead>
      <Load resource={both} label="layer status">
        {([st, rn]) => (
          <>
            <Callout tone="pending" title={`Layer state: ${st.layer_state ?? "unknown"}`} role="status">
              <p>
                Most gate steps are proven, but <code>make gate-L00</code> has not yet run to completion, neither from the working
                copy nor from a clean clone. Nothing on this page claims the gate has passed.
              </p>
            </Callout>
            <GateSummary status={st} />
            {rn === null ? (
              <Panel title="Dataset"><NoSnapshot /></Panel>
            ) : (
              <div class="grid two">
                <DatasetIdentity run={rn} />
                <BreakSummary run={rn} />
              </div>
            )}
            <Scope />
            <SourceFoot provenance={{ sources: [...st.provenance.sources, ...(rn?.provenance.sources ?? [])] }} />
          </>
        )}
      </Load>
    </>
  );
}
