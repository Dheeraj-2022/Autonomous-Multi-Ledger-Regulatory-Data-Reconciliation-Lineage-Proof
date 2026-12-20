import { useEffect, useRef, useState, type JSX } from "react";
import { api as defaultApi, type ApiClient } from "./api/client";
import { ApiContext } from "./api/context";
import { WORKBENCH_LAYER } from "./index";
import { href, parseRoute, type Route } from "./lib/route";
import { EmptyState, PageHead } from "./ui/components";
import { Icon, type IconName } from "./ui/icons";
import { BreakDetailView, BreakExplorer } from "./views/Breaks";
import { EvidenceInspector } from "./views/Evidence";
import { GateView } from "./views/Gate";
import { GoldenDetail, GoldenView } from "./views/Golden";
import { Overview } from "./views/Overview";
import { ComposeRun, RunDetailView, RunsList } from "./views/Runs";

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
  { section: "gate", label: "Gate & audit", icon: "gate" },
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

type Crumb = [label: string, link: string | null];

function view(route: Route): { node: JSX.Element; crumbs: Crumb[] } {
  const [section = "", first, second] = route.segments;
  switch (section) {
    case "":
      return { node: <Overview />, crumbs: [["Overview", null]] };
    case "runs":
      if (first === "compose") return { node: <ComposeRun />, crumbs: [["Dataset runs", href(["runs"])], ["Compose a generate command", null]] };
      if (first !== undefined) {
        return { node: <RunDetailView runId={first} tab={second ?? "identity"} />, crumbs: [["Dataset runs", href(["runs"])], [first, null]] };
      }
      return { node: <RunsList />, crumbs: [["Dataset runs", null]] };
    case "breaks":
      if (first !== undefined && second !== undefined) {
        return {
          node: <BreakDetailView runId={first} breakId={second} />,
          crumbs: [["Break explorer", href(["breaks"], { run: first })], [second, null]],
        };
      }
      return { node: <BreakExplorer route={route} />, crumbs: [["Break explorer", null]] };
    case "evidence":
      return {
        node: <EvidenceInspector route={route} runId={first} docId={second} />,
        crumbs: second === undefined ? [["Evidence inspector", null]] : [["Evidence inspector", href(["evidence"], { run: first })], [second, null]],
      };
    case "golden":
      if (first !== undefined) return { node: <GoldenDetail goldenId={first} />, crumbs: [["Golden set", href(["golden"])], [first, null]] };
      return { node: <GoldenView route={route} />, crumbs: [["Golden set", null]] };
    case "gate":
      return { node: <GateView route={route} />, crumbs: [["Gate & audit", null]] };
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
        crumbs: [["Not found", null]],
      };
  }
}

export function App(props: { client?: ApiClient }): JSX.Element {
  const route = useRoute();
  const [theme, toggleTheme] = useTheme();
  const section = route.segments[0] ?? "";
  const path = route.segments.join("/");
  const firstRender = useRef(true);
  const { node, crumbs } = view(route);
  const title = crumbs[crumbs.length - 1]?.[0] ?? "Overview";

  // Move focus to the new page's heading on navigation (not on filter changes).
  useEffect(() => {
    document.title = `${title} · Ledgerproof ${WORKBENCH_LAYER}`;
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    window.scrollTo(0, 0);
    document.getElementById("page-title")?.focus({ preventScroll: true });
  }, [path, title]);

  return (
    <ApiContext.Provider value={props.client ?? defaultApi}>
      <div className="shell">
        <a
          className="skip-link"
          href="#main"
          onClick={(e) => {
            e.preventDefault();
            document.getElementById("main")?.focus();
          }}
        >
          Skip to content
        </a>
        <aside className="sidebar">
          <a className="brand" href="#/">
            <span className="brand-mark" aria-hidden="true">
              <Icon name="shield" size={17} />
            </span>
            <span>
              <span className="brand-name">Ledgerproof</span>
              <br />
              <span className="brand-sub">L00 · Foundation &amp; golden sandbox</span>
            </span>
          </a>
          <nav className="nav" aria-label="Workbench">
            <span className="nav-label">Sandbox</span>
            {NAV.map((item) => (
              <a key={item.section} href={href(item.section === "" ? [] : [item.section])} aria-current={section === item.section ? "page" : undefined}>
                <Icon name={item.icon} />
                {item.label}
              </a>
            ))}
          </nav>
          <div className="sidebar-foot">
            <div className="identity">
              <span className="row" style={{ gap: "6px", color: "var(--synthetic)", fontWeight: 600 }}>
                <Icon name="flask" size={13} /> Synthetic data only
              </span>
              <span>All ledgers, counterparties and documents are generated. None is real financial data.</span>
            </div>
            <div className="identity">
              <span style={{ fontWeight: 600, color: "var(--ink-2)" }}>Not built in L00</span>
              <span>Ingestion, reconciliation, investigation, Cedar policy, approvals, write-back, audit hash chain.</span>
            </div>
            <button type="button" className="btn theme-toggle" onClick={toggleTheme} aria-pressed={theme === "dark"}>
              <Icon name={theme === "dark" ? "sun" : "moon"} size={14} />
              {theme === "dark" ? "Light theme" : "Dark theme"}
            </button>
          </div>
        </aside>
        <div className="main">
          <div className="topbar">
            <nav aria-label="Breadcrumb" className="crumbs">
              {crumbs.map(([label, link], i) => (
                <span key={`${String(i)}-${label}`} className="row" style={{ gap: "6px", flexWrap: "nowrap", minWidth: 0 }}>
                  {i > 0 && <span aria-hidden="true">/</span>}
                  {link === null ? <span aria-current="page">{label}</span> : <a href={link}>{label}</a>}
                </span>
              ))}
            </nav>
            <span className="sandbox-flag" title="Every value comes from local L00 artifacts through the read-only API. Nothing here is a live service.">
              <Icon name="flask" size={13} />
              Synthetic sandbox<span className="long">&nbsp;· read-only local API · no live services</span>
            </span>
          </div>
          <main id="main" className="content" tabIndex={-1}>
            {node}
          </main>
        </div>
        <div id="toast" className="toast" role="status" aria-live="polite" />
      </div>
    </ApiContext.Provider>
  );
}
