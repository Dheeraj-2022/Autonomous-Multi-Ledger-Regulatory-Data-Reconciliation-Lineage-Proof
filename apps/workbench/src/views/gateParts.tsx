import type { JSX } from "react";
import type { GateStep, GateStepState } from "../api/types";
import { href } from "../lib/route";
import { StatusPill } from "../ui/components";

const STATE_ORDER: readonly GateStepState[] = ["passed", "partial", "not-run", "unrecognized"];
const STATE_WORD: Record<GateStepState, string> = {
  passed: "passed",
  partial: "partial",
  "not-run": "not run",
  unrecognized: "unrecognized",
};

/** "6 passed · 1 partial · 1 not run": every state named in words, zero counts omitted after the first three. */
export function stepTally(steps: readonly GateStep[]): string {
  return STATE_ORDER.map((state) => [state, steps.filter((s) => s.state === state).length] as const)
    .filter(([state, n]) => n > 0 || state !== "unrecognized")
    .map(([state, n]) => `${String(n)} ${STATE_WORD[state]}`)
    .join(" · ");
}

/** One cell per gate step; each carries its state as a text pill, never colour alone. */
export function GateTrack(props: { steps: readonly GateStep[] }): JSX.Element {
  return (
    <ol className="gate-track" aria-label="L00 exit gate steps">
      {props.steps.map((s) => (
        <li key={s.index}>
          <a className={`gate-cell ${s.state}`} href={href(["gate"], { step: String(s.index) })}>
            <span className="bar" aria-hidden="true" />
            <span className="step-index">Step {s.index}</span>
            <span className="step-name">{s.name}</span>
            <StatusPill state={s.state} />
          </a>
        </li>
      ))}
    </ol>
  );
}

export function ExitGatePill(props: { exitGate: "pending" | "unrecognized" }): JSX.Element {
  return props.exitGate === "pending" ? (
    <StatusPill state="pending" label="Exit gate pending" />
  ) : (
    <StatusPill state="unrecognized" label="Exit gate state unrecognized" />
  );
}
