import { useEffect, type JSX } from "react";
import { useApiResource } from "../api/context";
import type { Configs, GateStep, GateStepState, GoldenSummary, LocalGateLog, LogStep, RunList, StatusReport } from "../api/types";
import { all } from "../api/useResource";
import type { Route } from "../lib/route";
import { Callout, Command, Hash, Load, Md, PageHead, Panel, SourceFoot, StatusPill } from "../ui/components";
import { ExitGatePill, GateTrack, stepTally } from "./gateParts";

const GROUPS: readonly { state: GateStepState; title: string }[] = [
  { state: "passed", title: "Proven" },
  { state: "partial", title: "Partial" },
  { state: "not-run", title: "Not run" },
  { state: "unrecognized", title: "Unrecognized result text" },
];

function Groups(props: { status: StatusReport }): JSX.Element {
  return (
    <dl className="kv">
      {GROUPS.map((g) => {
        const steps = props.status.steps.filter((s) => s.state === g.state);
        if (steps.length === 0 && g.state === "unrecognized") return null;
        return [
          <dt key={`${g.state}-t`}>
            <StatusPill state={g.state} label={`${g.title} (${String(steps.length)})`} />
          </dt>,
          <dd key={`${g.state}-d`}>{steps.length === 0 ? <span className="muted">none</span> : steps.map((s) => `${String(s.index)} ${s.name}`).join(" · ")}</dd>,
        ];
      })}
      <dt>
        <ExitGatePill exitGate={props.status.exit_gate} />
      </dt>
      <dd>
        STATUS.md records L00 as: <Md text={props.status.layer_state} />. STATUS.md is the authority; this page never reports the exit gate passed.
      </dd>
    </dl>
  );
}

function logOutcome(step: LogStep | undefined): JSX.Element {
  if (step === undefined) return <StatusPill state="not-run" label="Not reached in the log" />;
  if (step.outcome === "no-result") return <StatusPill state="pending" label="Started, no result recorded" />;
  return (
    <span className="row" style={{ gap: "6px" }}>
      <StatusPill state={step.outcome === "PASS" ? "passed" : "failed"} label={`${step.outcome} in the local log`} />
      {step.seconds !== null && <span className="small muted num">{step.seconds} s</span>}
    </span>
  );
}

function Steps(props: { status: StatusReport; log: LocalGateLog; focus: string | null }): JSX.Element {
  const { focus } = props;
  useEffect(() => {
    if (focus !== null) document.getElementById(`step-${focus}`)?.scrollIntoView({ block: "start" });
  }, [focus]);
  const byIndex = new Map(props.log.steps.map((s) => [s.index, s]));
  return (
    <Panel title="Gate steps" sub="Criterion, result and proof come from docs/STATUS.md, verbatim. The right-hand cell shows what the local gate log recorded, which is not authoritative." flush>
      <ol className="steps">
        {props.status.steps.map((s: GateStep) => (
          <li key={s.index} id={`step-${String(s.index)}`} className="step" style={focus === String(s.index) ? { background: "var(--accent-soft)" } : undefined}>
            <span className={`step-num ${s.state}`} aria-hidden="true">
              {s.index}
            </span>
            <div>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <h3>
                  Step {s.index}: {s.name}
                </h3>
                <StatusPill state={s.state} />
              </div>
              <div className="step-grid">
                <div>
                  <h4>Criterion</h4>
                  <p>
                    <Md text={s.criterion} capitalize />
                  </p>
                </div>
                <div>
                  <h4>Recorded result (STATUS.md)</h4>
                  <p>
                    <Md text={s.result_text} />
                  </p>
                </div>
                <div>
                  <h4>How it was proven</h4>
                  <p className="small" style={{ color: "var(--ink-2)" }}>
                    <Md text={s.proof} />
                  </p>
                </div>
                <div>
                  <h4>Local gate log</h4>
                  {props.log.log_present ? logOutcome(byIndex.get(s.index)) : <span className="muted">No local log</span>}
                </div>
              </div>
            </div>
          </li>
        ))}
      </ol>
    </Panel>
  );
}

function LogPanel(props: { log: LocalGateLog }): JSX.Element {
  const log = props.log;
  return (
    <Panel title="Local gate log (not authoritative)" sub={log.note}>
      {!log.log_present ? (
        <p className="muted">
          No <code>out/gates/L00-gate.log</code> on this machine. <code>make gate-L00</code> writes it.
        </p>
      ) : (
        <div className="stack" style={{ gap: "14px" }}>
          {!log.complete && (
            <Callout tone="warn" title="The logged run did not finish">
              <p>
                The log has no final verdict line{log.report_present ? "" : " and no out/gates/L00-report.json was written"}. It is
                not evidence of a full gate run.
              </p>
            </Callout>
          )}
          {log.status_disagreements.length > 0 && (
            <Callout tone="warn" title="This log disagrees with STATUS.md. STATUS is authoritative.">
              <ul>
                {log.status_disagreements.map((d) => (
                  <li key={d}>{d}</li>
                ))}
              </ul>
            </Callout>
          )}
          <dl className="kv">
            {log.steps.map((s) => [
              <dt key={`${String(s.index)}-t`}>
                {s.index} {s.name}
              </dt>,
              <dd key={`${String(s.index)}-d`}>
                <span className="row" style={{ gap: "8px" }}>
                  {logOutcome(s)}
                  {s.numbers_text !== null && <code className="small">{s.numbers_text}</code>}
                </span>
              </dd>,
            ])}
          </dl>
          {log.final_line !== null && (
            <p>
              Final line: <code>{log.final_line}</code>
            </p>
          )}
          <div>
            <h3 style={{ marginBottom: "6px" }}>Last lines (untrusted log text)</h3>
            <pre className="code">{log.tail.join("\n")}</pre>
          </div>
        </div>
      )}
    </Panel>
  );
}

function ConfigHashes(props: { configs: Configs }): JSX.Element {
  return (
    <Panel title="Configuration provenance" sub="The committed, versioned config files and their sha256. Every run records the id, version and sha256 of the config it used." flush>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">File</th>
              <th scope="col">Id · version</th>
              <th scope="col">sha256</th>
              <th scope="col">Schema</th>
            </tr>
          </thead>
          <tbody>
            {props.configs.files.map((f) => (
              <tr key={f.path}>
                <td>
                  <code>{f.path}</code>
                </td>
                <td>
                  <code>{f.config_id}</code> v{f.version}
                </td>
                <td>
                  <Hash value={f.sha256} label={`sha256 of ${f.path}`} />
                </td>
                <td>{f.schema_path === null ? <span className="muted">—</span> : <code>{f.schema_path}</code>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function DatasetHashes(props: { runs: RunList; golden: GoldenSummary }): JSX.Element {
  const source = props.golden.source_run.run;
  const rows = props.runs.runs.filter((r) => r.identity !== null);
  return (
    <Panel title="Dataset hashes" sub="Tree hashes recorded in each run.json (run.v1), next to golden v1's source_run.json. These are recorded values compared as strings; nothing is recomputed here." flush>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Record</th>
              <th scope="col">dataset_sha256</th>
              <th scope="col">output_sha256</th>
              <th scope="col">Same dataset as golden source</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">
                <code>evals/golden/v1/source_run.json</code>
              </th>
              <td>
                <Hash value={source.dataset_sha256} label="golden source dataset_sha256" />
              </td>
              <td>
                <Hash value={source.output_sha256} label="golden source output_sha256" />
              </td>
              <td>—</td>
            </tr>
            {rows.map((r) =>
              r.identity === null ? null : (
                <tr key={r.run_id}>
                  <th scope="row">
                    <code>out/chaos/{r.run_id}/run.json</code>
                  </th>
                  <td>
                    <Hash value={r.identity.dataset_sha256} label={`${r.run_id} dataset_sha256`} />
                  </td>
                  <td>
                    <Hash value={r.identity.output_sha256} label={`${r.run_id} output_sha256`} />
                  </td>
                  <td>{r.is_golden_source ? <StatusPill state="passed" label="Equal" /> : <StatusPill state="not-run" label="Different" />}</td>
                </tr>
              ),
            )}
          </tbody>
        </table>
      </div>
      {rows.length === 0 && (
        <p className="small muted" style={{ padding: "12px 20px" }}>
          No complete local run to compare.
        </p>
      )}
    </Panel>
  );
}

export function GateView(props: { route: Route }): JSX.Element {
  const res = all(
    useApiResource("status", (c, s) => c.status(s)),
    useApiResource("gate-log", (c, s) => c.gateLog(s)),
    useApiResource("configs", (c, s) => c.configs(s)),
    useApiResource("golden", (c, s) => c.golden(s)),
    useApiResource("runs", (c, s) => c.runs(s)),
  );
  const focus = props.route.query.get("step");
  return (
    <>
      <PageHead eyebrow="L00 · Exit gate and audit" title="Gate & audit">
        <p>
          The L00 exit gate (<code>make gate-L00</code>) runs 8 steps and stops at the first failure. This page separates what has
          been proven from what is partial or not run, and shows the content hashes that tie each artifact to its inputs.
        </p>
      </PageHead>
      <Callout tone="info" title="No audit hash chain exists in L00" role="note">
        <p>
          The per-tenant <code>audit_hash_chain</code> (I-5) and its KMS-signed daily anchor (C-3) start in L01. The hashes on this
          page are file content hashes. They are not a hash chain, and nothing here verifies one.
        </p>
      </Callout>
      <Load resource={res} label="gate evidence">
        {([status, log, configs, golden, runs], meta) => (
          <>
            <Callout
              tone={status.exit_gate === "pending" ? "pending" : "info"}
              title={`L00 exit gate: ${status.exit_gate === "pending" ? "pending" : "state unrecognized"} (${stepTally(status.steps)})`}
              role="status"
            >
              {status.to_close !== null && (
                <p>
                  <Md text={status.to_close} capitalize />
                </p>
              )}
              <Command value="make gate-L00" label="gate command" />
            </Callout>
            <Panel title="Gate state by group" sub={status.evidence_heading}>
              <Groups status={status} />
            </Panel>
            <GateTrack steps={status.steps} />
            <Steps status={status} log={log} focus={focus} />
            <div className="grid two">
              <LogPanel log={log} />
              <Panel title="Known gaps (STATUS.md)">
                <ol className="prose" style={{ paddingLeft: "18px", margin: 0 }}>
                  {status.known_gaps.map((g) => (
                    <li key={g.number}>
                      <strong>
                        <Md text={g.title} />
                      </strong>{" "}
                      <Md text={g.text} />
                    </li>
                  ))}
                </ol>
              </Panel>
            </div>
            <ConfigHashes configs={configs} />
            <DatasetHashes runs={runs} golden={golden} />
            <SourceFoot meta={meta} />
          </>
        )}
      </Load>
    </>
  );
}
