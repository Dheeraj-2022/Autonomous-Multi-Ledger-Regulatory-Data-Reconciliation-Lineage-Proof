import type { JSX } from "preact";
import { useEffect } from "preact/hooks";
import { data } from "../data";
import type { ConfigsFixture, GateLogFixture, GoldenFixture, Provenance, RunFixture, StatusFixture } from "../data/types";
import { href, type Route } from "../lib/route";
import { Callout, CopyButton, Hash, Load, Md, PageHead, Panel, SourceFoot, StatusPill } from "../ui/components";
import { all, useResource } from "../ui/resource";
import { GateTrack, stepTally } from "./Overview";

function logFor(log: GateLogFixture, name: string): JSX.Element {
  if (!log.present) return <span class="muted">No local log</span>;
  const done = log.finished?.find((f) => f.name === name);
  if (done !== undefined) {
    return (
      <span class="row" style={{ gap: "6px" }}>
        <StatusPill state={done.result === "PASS" ? "passed" : "failed"} label={`${done.result} in the log`} />
        <span class="small muted num">{done.seconds} s</span>
      </span>
    );
  }
  if (log.started?.some((s) => s.name === name) === true) {
    return <StatusPill state="pending" label="Started, no result recorded" />;
  }
  return <StatusPill state="not-run" label="Not reached in the log" />;
}

function Steps(props: { status: StatusFixture; log: GateLogFixture; focus: string | null }): JSX.Element {
  useEffect(() => {
    if (props.focus !== null) document.getElementById(`step-${props.focus}`)?.scrollIntoView({ block: "start" });
  }, [props.focus]);
  return (
    <Panel title="Gate steps" sub="Result and proof come from docs/STATUS.md, the record the owner maintains. The right-hand column shows what the local gate log recorded." flush>
      <ol class="steps">
        {props.status.steps.map((s) => (
          <li key={s.index} id={`step-${String(s.index)}`} class="step" style={props.focus === String(s.index) ? { background: "var(--accent-soft)" } : undefined}>
            <span class={`step-num ${s.state}`} aria-hidden="true">{s.index}</span>
            <div>
              <div class="row" style={{ justifyContent: "space-between" }}>
                <h3>Step {s.index}: {s.name}</h3>
                <StatusPill state={s.state} />
              </div>
              <div class="step-grid">
                <div>
                  <h4>Criterion</h4>
                  <p><Md text={s.criterion} capitalize /></p>
                </div>
                <div>
                  <h4>Recorded result (STATUS.md)</h4>
                  <p><Md text={s.result} /></p>
                </div>
                <div>
                  <h4>How it was proven</h4>
                  <p class="small" style={{ color: "var(--ink-2)" }}><Md text={s.proof} /></p>
                </div>
                <div>
                  <h4>Local gate log</h4>
                  {logFor(props.log, s.name)}
                </div>
              </div>
            </div>
          </li>
        ))}
      </ol>
    </Panel>
  );
}

function LogPanel(props: { log: GateLogFixture }): JSX.Element {
  const log = props.log;
  if (!log.present) {
    return (
      <Callout tone="info" title="No local gate log in this snapshot">
        <p><code>make gate-L00</code> streams to <code>out/gates/L00-gate.log</code>. None was present when the fixtures were extracted.</p>
      </Callout>
    );
  }
  const last = log.started?.[log.started.length - 1];
  const finishedLast = last !== undefined && log.finished?.some((f) => f.name === last.name) === true;
  return (
    <Panel title="Local gate log" sub="out/gates/L00-gate.log: a git-ignored local artifact, not reflected in STATUS.md.">
      <div class="stack" style={{ gap: "14px" }}>
        {!log.report_present && (
          <Callout tone="warn" title="The logged run did not finish">
            <p>
              {last !== undefined && !finishedLast
                ? `It started step ${String(last.index)} (${last.name}) and recorded no result for it. `
                : ""}
              No <code>out/gates/L00-report.json</code> was written. The gate writes that report only when it ends, so this log is
              not evidence of a full gate run.
            </p>
          </Callout>
        )}
        <dl class="kv">
          {(log.finished ?? []).map((f) => [
            <dt key={`${f.name}-t`}>{f.name}</dt>,
            <dd key={`${f.name}-d`}>
              <span class="row" style={{ gap: "8px" }}>
                <StatusPill state={f.result === "PASS" ? "passed" : "failed"} label={f.result} />
                <span class="small muted num">{f.seconds} s</span>
                {f.numbers !== "{}" && <code class="small">{f.numbers}</code>}
              </span>
            </dd>,
          ])}
        </dl>
        <div>
          <h3 style={{ marginBottom: "6px" }}>Last lines</h3>
          <pre class="code">{(log.tail ?? []).join("\n")}</pre>
        </div>
        <p class="small muted">
          This log's step 2 ran <code>make check</code>, which lints and typechecks the workbench as it was at that time. Changes made
          since then are not covered by it.
        </p>
      </div>
    </Panel>
  );
}

function HashRow(props: { label: string; value: string; note?: string }): JSX.Element {
  return (
    <tr>
      <th scope="row" style={{ position: "static", background: "transparent", fontWeight: 500, color: "var(--ink-2)", whiteSpace: "normal" }}>{props.label}</th>
      <td><Hash value={props.value} label={props.label} full /></td>
      <td class="small muted" style={{ whiteSpace: "normal" }}>{props.note ?? ""}</td>
    </tr>
  );
}

function Provenances(props: { run: RunFixture | null; golden: GoldenFixture; configs: ConfigsFixture }): JSX.Element {
  const g = props.golden.source_run;
  const r = props.run?.run;
  const same = (a: string | undefined, b: string): JSX.Element =>
    a === undefined ? <span class="muted">no dataset snapshot</span> : a === b ? <StatusPill state="passed" label="Equal" /> : <StatusPill state="failed" label="Different" />;
  return (
    <>
      <Panel title="Configuration provenance" sub="The committed config files. Each run records the id, version and sha256 of its effective config." flush>
        <div class="table-wrap">
          <table>
            <thead><tr><th scope="col">File</th><th scope="col">Id · version</th><th scope="col">sha256</th></tr></thead>
            <tbody>
              {props.configs.files.map((f) => (
                <tr key={f.path}>
                  <td><code>{f.path}</code></td>
                  <td><code>{f.config_id ?? "—"}</code> v{f.version ?? "?"}</td>
                  <td><Hash value={f.sha256} label={`sha256 of ${f.path}`} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      <Panel title="Dataset hashes" sub="Tree hashes from run.json (run.v1): sha256 over canonical JSON of sorted [relpath, sha256] pairs." flush>
        <div class="table-wrap">
          <table>
            <tbody>
              {r !== undefined && (
                <>
                  <HashRow label="dataset_sha256" value={r.dataset_sha256} note="ledgers/, reference/, manifest/, run/. Stable across platforms." />
                  <HashRow label="evidence_sha256" value={r.evidence_sha256} note="evidence/. Stable per platform and lockfile only." />
                  <HashRow label="output_sha256" value={r.output_sha256} note="Every file but run.json." />
                </>
              )}
              <HashRow label="golden v1 source dataset_sha256" value={g.run.dataset_sha256} note="From evals/golden/v1/source_run.json (committed)." />
            </tbody>
          </table>
        </div>
      </Panel>
      <Panel title="Cross-checks" sub="Plain string comparisons between recorded values. They compare what was recorded; they recompute nothing.">
        <dl class="kv">
          <dt>Snapshot dataset_sha256 = golden source</dt>
          <dd>{same(r?.dataset_sha256, g.run.dataset_sha256)}</dd>
          <dt>Snapshot generator config sha256 = golden source</dt>
          <dd>{same(r?.configs.generator.sha256, g.run.configs.generator.sha256)}</dd>
          <dt>Snapshot tolerances sha256 = golden source</dt>
          <dd>{same(r?.configs.tolerances.sha256, g.run.configs.tolerances.sha256)}</dd>
          <dt>Snapshot output_sha256 = golden source</dt>
          <dd>{same(r?.output_sha256, g.run.output_sha256)}</dd>
        </dl>
      </Panel>
    </>
  );
}

function FixtureSources(props: { list: Provenance[] }): JSX.Element {
  const seen = new Map<string, Provenance["sources"][number]>();
  for (const p of props.list) for (const s of p.sources) seen.set(s.path, s);
  return (
    <Panel title="Where every value in this workbench comes from" sub="Each fixture records its source files and their sha256 when extracted." flush>
      <div class="table-wrap">
        <table>
          <thead><tr><th scope="col">Source</th><th scope="col">Kind</th><th scope="col">sha256 at extraction</th></tr></thead>
          <tbody>
            {[...seen.values()].map((s) => (
              <tr key={s.path}>
                <td><code>{s.path}</code></td>
                <td>{s.kind === "repository" ? "Committed repository file" : <span class="tag synthetic">Local artifact (git-ignored)</span>}</td>
                <td><Hash value={s.sha256} label={`sha256 of ${s.path}`} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

export function GateView(props: { route: Route }): JSX.Element {
  const a = all(useResource(() => data.status(), "status"), useResource(() => data.gateLog(), "gate-log"), useResource(() => data.run(), "run"));
  const b = all(useResource(() => data.golden(), "golden"), useResource(() => data.configs(), "configs"));
  const both = all(a, b);
  const focus = props.route.query.get("step");
  return (
    <>
      <PageHead eyebrow="L00 · Exit gate and audit" title="Gate & provenance">
        <p>
          The L00 exit gate (<code>make gate-L00</code>) runs 8 steps and stops at the first failure. This page separates what has
          been proven from what is partial, not run or pending, and shows the hashes that tie each artifact to its inputs.
        </p>
      </PageHead>
      <Load resource={both} label="gate evidence">
        {([[status, log, run], [golden, configs]]) => (
          <>
            <Callout tone="pending" title={`L00 exit gate: not yet passed (${stepTally(status.steps)})`} role="status">
              <p><Md text={status.to_close ?? "See docs/STATUS.md."} capitalize /></p>
              <div class="cmd" style={{ marginTop: "6px" }}>
                <code>make gate-L00</code>
                <CopyButton value="make gate-L00" label="gate command" />
              </div>
            </Callout>
            <GateTrack steps={status.steps} />
            <Steps status={status} log={log} focus={focus} />
            <div class="grid two">
              <LogPanel log={log} />
              <Panel title="Known gaps (STATUS.md)">
                <ol class="prose" style={{ paddingLeft: "18px", margin: 0 }}>
                  {status.known_gaps.map((g) => <li key={g}><Md text={g} /></li>)}
                </ol>
              </Panel>
            </div>
            <Provenances run={run} golden={golden} configs={configs} />
            <Callout tone="info" title="Not claimed here: cryptographic audit chain">
              <p>
                The per-tenant <code>audit_hash_chain</code> (I-5) and its KMS-signed daily anchor (C-3) are later-layer work, starting
                in L01. This workbench shows recorded content hashes. It does not verify a hash chain, and none exists yet.{" "}
                <a href={href([])}>Back to the overview</a>.
              </p>
            </Callout>
            <FixtureSources list={[status.provenance, ...(log.provenance === undefined ? [] : [log.provenance]), ...(run === null ? [] : [run.provenance]), golden.provenance, configs.provenance]} />
            <SourceFoot provenance={status.provenance} />
          </>
        )}
      </Load>
    </>
  );
}
