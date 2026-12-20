/**
 * Which dataset run a run-scoped screen (breaks, evidence) reads. The route's `run` wins;
 * otherwise the golden-source run, otherwise the first complete run. With no complete run the
 * screen shows the create command (W2); nothing is invented.
 */
import type { JSX } from "react";
import type { RunList, RunListItem } from "../api/types";
import { withQuery, type Route } from "../lib/route";
import { Command, EmptyState, navigate } from "../ui/components";

export function pickRun(list: RunList, requested: string | undefined): RunListItem | undefined {
  if (requested !== undefined && requested !== "") return list.runs.find((r) => r.run_id === requested);
  const complete = list.runs.filter((r) => r.state === "complete");
  return complete.find((r) => r.is_golden_source) ?? complete[0];
}

/** The route with `run` set, so every filter and paging link keeps the run the screen is showing. */
export function pinRun(route: Route, runId: string): Route {
  const query = new URLSearchParams(route.query);
  if (!query.has("run")) query.set("run", runId);
  return { segments: route.segments, query };
}

export function runLabel(r: RunListItem): string {
  const tags = [r.state === "complete" ? null : r.state, r.is_golden_source ? "golden source" : null].filter((t) => t !== null);
  return tags.length === 0 ? r.run_id : `${r.run_id} (${tags.join(", ")})`;
}

export function RunPicker(props: { list: RunList; selected: string; route: Route; id: string }): JSX.Element {
  return (
    <div className="field">
      <label htmlFor={props.id}>Dataset run</label>
      <select
        id={props.id}
        value={props.selected}
        onChange={(e) => {
          navigate(withQuery(props.route, "run", e.currentTarget.value));
        }}
      >
        {props.list.runs.map((r) => (
          <option key={r.run_id} value={r.run_id} disabled={r.state !== "complete"}>
            {runLabel(r)}
          </option>
        ))}
      </select>
    </div>
  );
}

/** No usable run: either none exists (give the create command) or the requested one is missing or broken. */
export function NoRun(props: { list: RunList; requested: string | undefined }): JSX.Element {
  const asked = props.requested !== undefined && props.requested !== "" ? props.list.runs.find((r) => r.run_id === props.requested) : undefined;
  if (props.requested !== undefined && props.requested !== "" && asked === undefined) {
    return (
      <EmptyState title={`No dataset run named ${props.requested}`} icon="runs">
        <p>
          Runs are read from <code>{props.list.chaos_root}</code>. <a href="#/runs">See the runs that exist</a>.
        </p>
      </EmptyState>
    );
  }
  if (asked !== undefined && asked.state !== "complete") {
    return (
      <EmptyState title={`Run ${asked.run_id} is ${asked.state}`} icon="runs">
        <p>{asked.problem ?? "Its run record is not usable."} Regenerate it:</p>
        <Command value={props.list.create_command} label="generate command" />
      </EmptyState>
    );
  }
  return (
    <EmptyState title="No dataset has been generated yet" icon="runs">
      <p>
        Datasets are never committed (<code>out/</code> is git-ignored). Generate the L00 dataset at the repository root, then
        reload:
      </p>
      <Command value={props.list.create_command} label="generate command" />
    </EmptyState>
  );
}
