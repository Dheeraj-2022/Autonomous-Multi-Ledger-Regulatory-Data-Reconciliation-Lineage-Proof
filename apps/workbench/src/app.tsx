import type { JSX } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { WORKBENCH_LAYER } from "./index";
import { href, parseRoute, type Route } from "./lib/route";
import { Icon, type IconName } from "./ui/icons";
import { EmptyState, PageHead } from "./ui/components";
import { BreakDetail, BreakExplorer } from "./views/Breaks";
import { EvidenceInspector } from "./views/Evidence";
import { GateView } from "./views/Gate";
import { GoldenDetail, GoldenView } from "./views/Golden";
import { Overview } from "./views/Overview";
import { ComposeRun, RunDetail, RunsList } from "./views/Runs";

interface NavItem {
  section: string;
  label: string;
  icon: IconName;
}

const NAV: NavItem[] = [
  { section: "", label: "Overview", icon: "overview" },
  { section: "runs", label: "Dataset runs", icon: "runs" },
  { section: "breaks", label: "Break explorer", icon: "breaks" },
  { section: "evidence", label: "Evidence inspector", icon: "evidence" },
  { section: "golden", label: "Golden set", icon: "golden" },
  { section: "gate", label: "Gate & provenance", icon: "gate" },
];

function useRoute(): Route {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  useEffect(() => {
    const onChange = (): void => {
      setRoute(parseRoute(window.location.hash));
    };
    window.addEventListener("hashchange", onChange);
    return () => {
      window.removeEventListener("hashchange", onChange);
    };
  }, []);
  return route;
}

function useTheme(): [string, () => void] {
  const [theme, setTheme] = useState(() => document.documentElement.getAttribute("data-theme") ?? "light");
  const toggle = (): void => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try {
      localStorage.setItem("lp-theme", next);
    } catch {
      // Storage may be unavailable (private mode); the toggle still applies to this page.
    }
    setTheme(next);
  };
  return [theme, toggle];
}

function view(route: Route): { node: JSX.Element; crumbs: [string, string | null][] } {
  const [section = "", id, extra] = route.segments;
  const crumb = (label: string, link: string | null): [string, string | null] => [label, link];
  switch (section) {
    case "":
      return { node: <Overview />, crumbs: [crumb("Overview", null)] };
    case "runs":
      if (id === "compose") return { node: <ComposeRun />, crumbs: [crumb("Dataset runs", href(["runs"])), crumb("Compose a generate command", null)] };
      if (id !== undefined) return { node: <RunDetail id={id} tab={extra ?? "metadata"} />, crumbs: [crumb("Dataset runs", href(["runs"])), crumb(id, null)] };
      return { node: <RunsList />, crumbs: [crumb("Dataset runs", null)] };
    case "breaks":
      if (id !== undefined) return { node: <BreakDetail breakKey={id} />, crumbs: [crumb("Break explorer", href(["breaks"])), crumb(id, null)] };
      return { node: <BreakExplorer route={route} />, crumbs: [crumb("Break explorer", null)] };
    case "evidence":
      return { node: <EvidenceInspector route={route} docId={id} />, crumbs: id === undefined ? [crumb("Evidence inspector", null)] : [crumb("Evidence inspector", href(["evidence"])), crumb(id, null)] };
    case "golden":
      if (id !== undefined) return { node: <GoldenDetail goldenId={id} />, crumbs: [crumb("Golden set", href(["golden"])), crumb(id, null)] };
      return { node: <GoldenView route={route} />, crumbs: [crumb("Golden set", null)] };
    case "gate":
      return { node: <GateView route={route} />, crumbs: [crumb("Gate & provenance", null)] };
    default:
      return {
        node: (
          <>
            <PageHead eyebrow={WORKBENCH_LAYER} title="Page not found" />
            <EmptyState title="There is no workbench page at this address">
              <p>
                <a href="#/">Return to the overview</a>
              </p>
            </EmptyState>
          </>
        ),
        crumbs: [crumb("Not found", null)],
      };
  }
}

export function App(): JSX.Element {
  const route = useRoute();
  const [theme, toggleTheme] = useTheme();
  const section = route.segments[0] ?? "";
  const path = route.segments.join("/");
  const firstRender = useRef(true);
  const { node, crumbs } = view(route);

  // Move focus to the new page's heading on navigation (not on filter changes).
  useEffect(() => {
    const label = crumbs[crumbs.length - 1]?.[0] ?? "Overview";
    document.title = `${label} · Ledgerproof ${WORKBENCH_LAYER}`;
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    window.scrollTo(0, 0);
    const heading = document.getElementById("page-title");
    heading?.focus({ preventScroll: true });
  }, [path]);

  return (
    <div class="shell">
      <a class="skip-link" href="#main" onClick={(e) => { e.preventDefault(); document.getElementById("main")?.focus(); }}>
        Skip to content
      </a>
      <aside class="sidebar">
        <a class="brand" href="#/">
          <span class="brand-mark" aria-hidden="true">
            <Icon name="shield" size={17} />
          </span>
          <span>
            <span class="brand-name">Ledgerproof</span>
            <br />
            <span class="brand-sub">L00 · Foundation &amp; golden sandbox</span>
          </span>
        </a>
        <nav class="nav" aria-label="Workbench">
          <span class="nav-label">Sandbox</span>
          {NAV.map((item) => (
            <a key={item.section} href={href(item.section === "" ? [] : [item.section])} aria-current={section === item.section ? "page" : undefined}>
              <Icon name={item.icon} />
              {item.label}
            </a>
          ))}
        </nav>
        <div class="sidebar-foot">
          <div class="identity">
            <span class="row" style={{ gap: "6px", color: "var(--synthetic)", fontWeight: 600 }}>
              <Icon name="flask" size={13} /> Synthetic data only
            </span>
            <span>All ledgers, counterparties and documents are generated. None is real financial data.</span>
          </div>
          <div class="identity">
            <span style={{ fontWeight: 600, color: "var(--ink-2)" }}>Not built in L00</span>
            <span>Ingestion, matcher API, investigator, Cedar policy, approvals, write-back, audit hash chain.</span>
          </div>
          <button type="button" class="btn theme-toggle" onClick={toggleTheme} aria-pressed={theme === "dark"}>
            <Icon name={theme === "dark" ? "sun" : "moon"} size={14} />
            {theme === "dark" ? "Light theme" : "Dark theme"}
          </button>
        </div>
      </aside>
      <div class="main">
        <div class="topbar">
          <nav aria-label="Breadcrumb" class="crumbs">
            {crumbs.map(([label, link], i) => (
              <span key={label} class="row" style={{ gap: "6px", flexWrap: "nowrap", minWidth: 0 }}>
                {i > 0 && <span aria-hidden="true">/</span>}
                {link === null ? <span aria-current="page">{label}</span> : <a href={link}>{label}</a>}
              </span>
            ))}
          </nav>
          <span class="sandbox-flag" title="Every value in this workbench comes from the deterministic chaos generator, never from a real ledger.">
            <Icon name="flask" size={13} />
            Synthetic sandbox<span class="long">&nbsp;· seed 42 · no live services</span>
          </span>
        </div>
        <main id="main" class="content" tabIndex={-1}>
          {node}
        </main>
      </div>
      <div id="toast" class="toast" role="status" aria-live="polite" />
    </div>
  );
}
