import type { JSX } from "preact";

/** Small stroke icons (16px grid). Decorative unless a label is given. */
type IconName =
  | "overview" | "runs" | "breaks" | "evidence" | "golden" | "gate"
  | "check" | "partial" | "circle" | "clock" | "copy" | "flask" | "shield"
  | "alert" | "info" | "arrow" | "doc" | "mail" | "scan" | "x" | "sun" | "moon" | "terminal";

const PATHS: Record<IconName, JSX.Element> = {
  overview: <><rect x="2" y="2" width="5" height="5" rx="1" /><rect x="9" y="2" width="5" height="5" rx="1" /><rect x="2" y="9" width="5" height="5" rx="1" /><rect x="9" y="9" width="5" height="5" rx="1" /></>,
  runs: <><ellipse cx="8" cy="3.5" rx="5" ry="1.8" /><path d="M3 3.5v9c0 1 2.2 1.8 5 1.8s5-.8 5-1.8v-9M3 8c0 1 2.2 1.8 5 1.8S13 9 13 8" /></>,
  breaks: <><path d="M2 5h5l2 6h5" /><circle cx="7" cy="5" r="1.2" /><circle cx="9" cy="11" r="1.2" /></>,
  evidence: <><path d="M4 1.8h5.5L12.5 5v9.2H4z" /><path d="M9.5 1.8V5h3M6 8h4.5M6 10.5h4.5" /></>,
  golden: <><path d="M8 1.8l1.9 3.9 4.3.6-3.1 3 .7 4.3L8 11.6l-3.8 2 .7-4.3-3.1-3 4.3-.6z" /></>,
  gate: <><path d="M3 14V3.5L8 2l5 1.5V14" /><path d="M6 14V8h4v6" /></>,
  check: <path d="M3 8.5l3 3 7-7" />,
  partial: <><circle cx="8" cy="8" r="5.5" /><path d="M8 2.5v11A5.5 5.5 0 0 1 8 2.5z" fill="currentColor" /></>,
  circle: <circle cx="8" cy="8" r="5.5" stroke-dasharray="2.2 2" />,
  clock: <><circle cx="8" cy="8" r="5.8" /><path d="M8 4.5V8l2.5 1.6" /></>,
  copy: <><rect x="5" y="5" width="8.5" height="8.5" rx="1.5" /><path d="M3 10.5V3.8C3 3.3 3.3 3 3.8 3h6.7" /></>,
  flask: <><path d="M6 1.8h4M6.8 1.8v4L2.8 13c-.4.7.1 1.3.8 1.3h8.8c.7 0 1.2-.6.8-1.3L9.2 5.8v-4" /><path d="M4.5 10h7" /></>,
  shield: <><path d="M8 1.8l5 2v4.3c0 3-2.2 5.2-5 6.1-2.8-.9-5-3.1-5-6.1V3.8z" /></>,
  alert: <><path d="M8 2l6.3 11.2H1.7z" /><path d="M8 6.5v3.2M8 11.6v.1" /></>,
  info: <><circle cx="8" cy="8" r="6" /><path d="M8 7.2v4M8 4.9v.1" /></>,
  arrow: <path d="M2.5 8h10M9 4.5L12.5 8 9 11.5" />,
  doc: <><path d="M4 1.8h5.5L12.5 5v9.2H4z" /><path d="M9.5 1.8V5h3" /></>,
  mail: <><rect x="1.8" y="3.5" width="12.4" height="9" rx="1.2" /><path d="M2.2 4.2L8 8.8l5.8-4.6" /></>,
  scan: <><path d="M2 5V2.5h2.5M11.5 2.5H14V5M14 11v2.5h-2.5M4.5 13.5H2V11" /><path d="M2 8h12" /></>,
  x: <path d="M4 4l8 8M12 4l-8 8" />,
  sun: <><circle cx="8" cy="8" r="2.8" /><path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1" /></>,
  moon: <path d="M13 9.8A5.5 5.5 0 0 1 6.2 3a5.5 5.5 0 1 0 6.8 6.8z" />,
  terminal: <><rect x="1.8" y="2.5" width="12.4" height="11" rx="1.5" /><path d="M4.5 6l2 2-2 2M8 10.5h3.5" /></>,
};

export function Icon(props: { name: IconName; size?: number; label?: string }): JSX.Element {
  const size = props.size ?? 16;
  const labelled = props.label !== undefined;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      stroke-width="1.5"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden={labelled ? undefined : "true"}
      role={labelled ? "img" : undefined}
      aria-label={props.label}
      focusable="false"
    >
      {PATHS[props.name]}
    </svg>
  );
}

export type { IconName };
