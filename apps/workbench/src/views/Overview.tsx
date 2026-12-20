import type { JSX } from "react";
import { useApiResource } from "../api/context";
import type { Capabilities, RunListItem, StatusReport } from "../api/types";
import { all } from "../api/useResource";
import { href } from "../lib/route";
import { CATEGORIES, SUBTYPES, humanize } from "../lib/taxonomy";
import { BarList, Callout, Command, Hash, Load, Md, PageHead, Panel, SourceFoot, Stat, StatusPill, count } from "../ui/components";
import { Icon } from "../ui/icons";
import { ExitGatePill, GateTrack, stepTally } from "./gateParts";

function GateSummary(props: { status: StatusReport }): JSX.Element {
  const st = props.status;
  return (
    <Panel
      title="L00 exit gate"
      sub={`${stepTally(st.steps)}. Source: docs/STATUS.md (${st.evidence_context ?? "context not stated"}).`}
      actions={
        <a className="btn" href={href(["gate"])}>
          Gate evidence <Icon name="arrow" size={14} />
        </a>
      }
    >
      <div className="stack" style={{ gap: "14px" }}>
        <GateTrack steps={st.steps} />
        {st.to_close !== null && (
          <Callout tone="pending" title="What remains to close L00">
            <p>
              <Md text={st.to_close} capitalize />
            </p>
          </Callout>
        )}
      </div>
    </Panel>
  );
}

function CapabilityPanel(props: { caps: Capabilities }): JSX.Element {
  const c = props.caps;
  return (
    <Panel title="What this workbench can and cannot do" sub={c.disclosure}>
      <div className="grid two">
        <div className="prose">
          <h3 style={{ color: "var(--ink)" }}>Available now (read-only)</h3>
          <ul>
            {c.available.map((cap) => (
              <li key={cap.id}>
                <StatusPill state="passed" label="Available" /> <strong>{cap.name}</strong>: {cap.description}
              </li>
            ))}
          </ul>
        </div>
        <div className="prose">
          <h3 style={{ color: "var(--ink)" }}>Not available in L00</h3>
          <ul>
            {c.unavailable.map((cap) => (
              <li key={cap.id}>
                <StatusPill state="not-run" label={cap.owning_layer === undefined || cap.owning_layer === null ? "Not built" : `Owned by ${cap.owning_layer}`} />{" "}
                <strong>{cap.name}</strong>: {cap.description}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Panel>
  );
}

function RunSummary(props: { item: RunListItem }): JSX.Element {
  const res = useApiResource(`run:${props.item.run_id}`, (c, s) => c.run(props.item.run_id, s));
  return (
    <Load resource={res} label="dataset run">
      {(run, meta) => {
        const r = run.record;
        const s = run.summary;
        const items = CATEGORIES.map((cat) => ({
          key: cat,
          label: humanize(cat),
          value: SUBTYPES.filter((t) => t.category === cat).reduce((n, t) => n + (s.per_subtype[t.id] ?? 0), 0),
          href: href(["breaks"], { run: run.run_id, category: cat }),
        }));
        return (
          <>
            <div className="grid two">
              <Panel
                title="Dataset identity"
                sub={run.is_golden_source ? "The run golden set v1 was built from (dataset_sha256 matches source_run.json)." : "A locally generated run."}
                actions={
                  <a className="btn" href={href(["runs", run.run_id])}>
                    Open run <Icon name="arrow" size={14} />
                  </a>
                }
              >
                <dl className="kv">
                  <dt>Run</dt>
                  <dd>
                    <code>{run.dataset_dir}</code>
                  </dd>
                  <dt>Seed · rows</dt>
                  <dd className="num">
                    {r.seed} · {count(r.rows)} gateway rows
                  </dd>
                  <dt>Evidence</dt>
                  <dd>{r.evidence ? "Rendered (--evidence all)" : "Not rendered (--evidence none)"}</dd>
                  <dt>Generator</dt>
                  <dd>
                    <code>
                      {r.generator.package} {r.generator.version}
                    </code>
                  </dd>
                  <dt>Configs</dt>
                  <dd>
                    <code>
                      {r.configs.generator.id} v{r.configs.generator.version}
                    </code>{" "}
                    ·{" "}
                    <code>
                      {r.configs.tolerances.id} v{r.configs.tolerances.version}
                    </code>
                  </dd>
                  <dt>dataset_sha256</dt>
                  <dd>
                    <Hash value={r.dataset_sha256} label="dataset_sha256" />
                  </dd>
                  <dt>Golden v1 source</dt>
                  <dd>
                    {run.is_golden_source ? (
                      <StatusPill state="passed" label="Same dataset_sha256 as source_run.json" />
                    ) : (
                      <StatusPill state="not-run" label="Different dataset from golden v1's source" />
                    )}
                  </dd>
                </dl>
              </Panel>
              <Panel title="Injected break events" sub="Generator ground truth (manifest/summary.json): test labels, not detected breaks.">
                <div className="stack" style={{ gap: "16px" }}>
                  <div className="stats">
                    <Stat label="Break events" value={count(s.break_events)} note={`event rate ${s.event_rate}`} />
                    <Stat label="Gateway rows touched" value={count(s.gateway_rows_touched)} note={`of ${count(s.gateway_rows)} (${s.rows_touched_rate})`} />
                    <Stat label="Batches broken" value={`${count(s.batches_broken)} / ${count(s.batches_total)}`} note={`fraction ${s.broken_batch_fraction}`} />
                  </div>
                  <BarList items={items} caption="Break events per category" />
                </div>
              </Panel>
            </div>
            <SourceFoot meta={meta} />
          </>
        );
      }}
    </Load>
  );
}

function DatasetSection(): JSX.Element {
  const res = useApiResource("runs", (c, s) => c.runs(s));
  return (
    <Load resource={res} label="dataset runs">
      {(list) => {
        const complete = list.runs.filter((r) => r.state === "complete");
        const chosen = complete.find((r) => r.is_golden_source) ?? complete[0];
        if (chosen === undefined) {
          return (
            <Panel title="Dataset">
              <Callout tone="info" title="No dataset has been generated on this machine">
                <p>
                  Datasets are never committed (<code>out/</code> is git-ignored). Run this at the repository root, then reload:
                </p>
                <Command value={list.create_command} label="generate command" />
              </Callout>
            </Panel>
          );
        }
        return <RunSummary item={chosen} />;
      }}
    </Load>
  );
}

export function Overview(): JSX.Element {
  const res = all(
    useApiResource("status", (c, s) => c.status(s)),
    useApiResource("capabilities", (c, s) => c.capabilities(s)),
  );
  return (
    <>
      <PageHead eyebrow="L00 · Overview" title="Foundation & golden sandbox">
        <p>
          L00 lays the ground every later layer depends on. A deterministic generator produces three synthetic ledgers with known,
          labelled breaks. An independent oracle must find exactly those breaks from the ledgers alone, and a versioned golden
          set records the answers a correct system gives.
        </p>
      </PageHead>
      <Callout tone="synthetic" title="Synthetic sandbox data only" role="note">
        <p>
          Every ledger, counterparty and document shown here was generated by <code>lp-chaos</code>. None of it is real financial
          data, and labels are test ground truth, not detections.
        </p>
      </Callout>
      <Load resource={res} label="layer status">
        {([st, caps], meta) => (
          <>
            <Callout tone="pending" title={`Layer state: ${st.layer_state}`} role="status">
              <p className="row" style={{ gap: "8px" }}>
                <ExitGatePill exitGate={st.exit_gate} />
                <span>
                  Gate steps: {stepTally(st.steps)}. Nothing on this page claims the L00 exit gate has passed.
                </span>
              </p>
            </Callout>
            <GateSummary status={st} />
            <DatasetSection />
            <CapabilityPanel caps={caps} />
            <SourceFoot meta={meta} />
          </>
        )}
      </Load>
    </>
  );
}
