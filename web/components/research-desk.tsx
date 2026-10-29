"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  Activity,
  ArrowDownToLine,
  ArrowRight,
  ArrowUpRight,
  BarChart3,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  CircleHelp,
  Command,
  Database,
  FileText,
  FlaskConical,
  Gauge,
  Layers3,
  LayoutDashboard,
  Loader2,
  PanelLeftClose,
  Plus,
  Search,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Target,
  TrendingUp,
  Wifi,
  X,
  type LucideIcon,
} from "lucide-react";
import { callTool, requestJson } from "@/lib/api";
import { DEMO_ISSUERS, demoFinancials } from "@/lib/demo";
import {
  latest,
  metricLabel,
  money,
  monthLabel,
  percentChange,
  periodOf,
  rowsFor,
  shortDate,
  type ReportingPeriod,
} from "@/lib/financials";
import type {
  CompanyFinancials,
  CompanyResult,
  FinancialRow,
  Issuer,
  WorkspaceResult,
} from "@/lib/types";
import { ResearchPanels, type ResearchTab } from "./research-panels";

type Tab = "overview" | "financials" | ResearchTab;
const NAV: { id: Tab; label: string; icon: LucideIcon }[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "financials", label: "Financials", icon: BarChart3 },
  { id: "filings", label: "Filings & sources", icon: FileText },
  { id: "thesis", label: "Thesis watch", icon: Target },
  { id: "screen", label: "Screen & compare", icon: SlidersHorizontal },
  { id: "valuation", label: "Valuation", icon: TrendingUp },
  { id: "guidance", label: "Guidance", icon: BookOpen },
];
const EMPTY: CompanyFinancials = { rows: [] };
function errorText(e: unknown) {
  return e instanceof Error
    ? e.message
    : "This action could not be completed. Please try again.";
}

export function ResearchDesk() {
  const [workspace, setWorkspace] = useState<WorkspaceResult | null>(null),
    [selected, setSelected] = useState<Issuer | null>(null);
  const [data, setData] = useState<CompanyResult | null>(null),
    [demo, setDemo] = useState(false),
    [tab, setTab] = useState<Tab>("overview");
  const [loading, setLoading] = useState(true),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const [basis, setBasis] = useState("consolidated"),
    [currency, setCurrency] = useState("USD"),
    [period, setPeriod] = useState<ReportingPeriod>("quarterly");
  const [query, setQuery] = useState(""),
    [searchOpen, setSearchOpen] = useState(false),
    [addOpen, setAddOpen] = useState(false),
    [settingsOpen, setSettingsOpen] = useState(false);
  const [evidence, setEvidence] = useState<FinancialRow | null>(null),
    [revision, setRevision] = useState(0),
    [asOf, setAsOf] = useState("");
  const search = useRef<HTMLInputElement>(null),
    modeRef = useRef(false),
    selectedIdRef = useRef<string | null>(null),
    initialMode = useRef(false),
    liveAsOf = useRef(new Date().toISOString());
  const issuers = demo ? DEMO_ISSUERS : workspace?.companies || [];
  const financials = demo
    ? demoFinancials(selected?.entity_id)
    : data?.financials || null;
  const currentAsOf = demo
    ? "2026-06-01T00:00:00Z"
    : asOf || data?.financials.as_of || liveAsOf.current;
  const sourceRows = uniqueSources(financials);
  const storedSynthetic =
    !demo &&
    Boolean(
      financials?.rows.some(
        (row) => row.snapshot?.provider === "synthetic_example",
      ),
    );
  const go = (id: Tab) => {
    setTab(id);
    setError("");
    setNotice("");
    if (!demo && (id === "overview" || id === "financials"))
      setRevision((n) => n + 1);
  };
  function choose(issuer: Issuer) {
    selectedIdRef.current = issuer.entity_id;
    setSelected(issuer);
    setCurrency(issuer.market === "IN" ? "INR" : "USD");
    setData(null);
    setQuery("");
    setSearchOpen(false);
    setEvidence(null);
    setError("");
  }
  function openDemo() {
    modeRef.current = true;
    setDemo(true);
    setBasis("consolidated");
    choose(DEMO_ISSUERS[0]);
    setTab("overview");
    setError("");
  }
  function openWorkspace() {
    modeRef.current = false;
    setDemo(false);
    setData(null);
    if (workspace?.companies[0]) choose(workspace.companies[0]);
    else {
      selectedIdRef.current = null;
      setSelected(null);
    }
    setRevision((n) => n + 1);
    setTab("overview");
  }
  useEffect(() => {
    const keyboard = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key === "k") {
        event.preventDefault();
        search.current?.focus();
        setSearchOpen(true);
      }
      if (event.key === "Escape") setSearchOpen(false);
    };
    window.addEventListener("keydown", keyboard);
    return () => window.removeEventListener("keydown", keyboard);
  }, []);
  useEffect(() => {
    let alive = true;
    if (!initialMode.current) {
      initialMode.current = true;
      if (new URLSearchParams(window.location.search).get("demo") === "1")
        openDemo();
    }
    requestJson<WorkspaceResult>("/api/workspace")
      .then((result) => {
        if (!alive) return;
        setWorkspace(result);
        if (!modeRef.current && !selectedIdRef.current && result.companies[0])
          choose(result.companies[0]);
      })
      .catch((e) => {
        if (alive) {
          setWorkspace({
            configured: false,
            connected: false,
            companies: [],
            error: { code: "workspace_unavailable", message: errorText(e) },
          });
        }
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
    // Workspace bootstrap is intentionally independent of selected company state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [revision]);
  useEffect(() => {
    if (demo || !selected) return;
    let alive = true;
    const abort = new AbortController();
    setBusy(true);
    setError("");
    const at = asOf || new Date().toISOString();
    liveAsOf.current = at;
    const params = new URLSearchParams({
      entity_id: selected.entity_id,
      as_of: at,
      basis,
      currency,
    });
    requestJson<CompanyResult>(`/api/company?${params}`, {
      signal: abort.signal,
    })
      .then((result) => {
        if (alive) setData(result);
      })
      .catch((e) => {
        if (alive && !(e instanceof DOMException && e.name === "AbortError"))
          setError(errorText(e));
      })
      .finally(() => {
        if (alive) setBusy(false);
      });
    return () => {
      alive = false;
      abort.abort();
    };
  }, [selected, demo, basis, currency, asOf, revision]);
  async function sync() {
    if (demo || !selected) return;
    setBusy(true);
    setError("");
    try {
      const result = await callTool<{
        updated_fact_ids?: string[];
        warnings?: string[];
      }>("sync_company_filings", {
        entity_id: selected.entity_id,
        allow_cached: false,
      });
      setNotice(
        `${result.updated_fact_ids?.length || 0} new facts imported. Source limits and warnings remain available in Filings & sources.`,
      );
      setRevision((n) => n + 1);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  function exportResearch() {
    if (!selected) return;
    const blob = new Blob(
      [
        JSON.stringify(
          {
            company: selected,
            as_of: currentAsOf,
            synthetic: demo,
            financials,
            sources: demo ? null : data?.sourceStatus,
          },
          null,
          2,
        ),
      ],
      { type: "application/json" },
    );
    const url = URL.createObjectURL(blob),
      anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${selected.entity_id.replaceAll(":", "-")}-research.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  }
  const matches = issuers
    .filter((i) =>
      `${i.entity_name} ${i.entity_id}`
        .toLowerCase()
        .includes(query.toLowerCase()),
    )
    .slice(0, 8);
  const companyTitle = selected?.entity_name || "Your next idea starts here";
  const connected = workspace?.connected;
  return (
    <div className="workspace-shell">
      <a className="skip-link" href="#workspace-main">
        Skip to research
      </a>
      <aside className="sidebar">
        <a className="brand" href="/" aria-label="Quant Brain home">
          <span className="brand-mark">
            <Activity size={22} />
          </span>
          <span>
            quant<span className="brand-light">brain</span>
            <sup>MCP</sup>
          </span>
        </a>
        <div className="workspace-picker">
          <span className="workspace-monogram">Q</span>
          <div>
            <strong>Research workspace</strong>
            <span>{demo ? "Demonstration" : "Personal · self-hosted"}</span>
          </div>
          <Layers3 size={15} />
        </div>
        <div className="nav-label">RESEARCH</div>
        <nav aria-label="Research sections">
          {NAV.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              aria-label={label}
              title={label}
              className={`nav-item ${tab === id ? "active" : ""}`}
              onClick={() => go(id)}
            >
              <Icon size={17} />
              <span>{label}</span>
              {id === "thesis" && demo ? (
                <span className="nav-count">2</span>
              ) : null}
              {tab === id ? <span className="nav-active-dot" /> : null}
            </button>
          ))}
        </nav>
        <div className="sidebar-separator" />
        <div className="nav-label company-list-label">
          COMPANIES
          <button
            className="icon-button"
            aria-label="Add a company"
            onClick={() => setAddOpen(true)}
            disabled={demo}
          >
            <Plus size={15} />
          </button>
        </div>
        <div className="company-list">
          {issuers.slice(0, 5).map((issuer, index) => (
            <button
              key={issuer.entity_id}
              className={`company-item ${selected?.entity_id === issuer.entity_id ? "selected" : ""}`}
              onClick={() => choose(issuer)}
            >
              <span className={`company-dot tone-${index % 3}`}>
                {issuer.entity_name[0]}
              </span>
              <span>{issuer.entity_name}</span>
              {selected?.entity_id === issuer.entity_id ? (
                <ChevronRight size={13} />
              ) : null}
            </button>
          ))}
        </div>
        {!issuers.length ? (
          <button className="empty-company" onClick={() => setAddOpen(true)}>
            <Plus size={15} />
            Add your first company
          </button>
        ) : null}
        <div className="sidebar-bottom">
          <div className="mcp-note">
            <span className="mcp-note-icon">
              <Sparkles size={16} />
            </span>
            <strong>Your research. Any model.</strong>
            <p>Use the same evidence through your favorite MCP client.</p>
            <button onClick={() => setSettingsOpen(true)}>
              Connection details <ArrowUpRight size={13} />
            </button>
          </div>
          <button
            className="nav-item secondary"
            aria-label="Workspace settings"
            title="Workspace settings"
            onClick={() => setSettingsOpen(true)}
          >
            <Settings2 size={17} />
            <span>Workspace settings</span>
          </button>
          <div className="local-status">
            <span className={`connection-dot ${connected ? "online" : ""}`} />
            {demo
              ? "Synthetic demo"
              : connected
                ? "Local MCP connected"
                : "MCP not connected"}
            <span className="version">66 tools</span>
          </div>
        </div>
      </aside>
      <div className="workspace-body">
        <header className="topbar">
          <div className="breadcrumb">
            <span>Workspace</span>
            <ChevronRight size={13} />
            <strong>{NAV.find((n) => n.id === tab)?.label}</strong>
          </div>
          <div className="topbar-actions">
            <div className="search-box">
              <Search size={16} />
              <input
                ref={search}
                aria-label="Search companies in workspace"
                placeholder="Search companies..."
                value={query}
                onFocus={() => setSearchOpen(true)}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setSearchOpen(true);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && matches[0]) choose(matches[0]);
                }}
              />
              <kbd>
                <Command size={10} /> K
              </kbd>
              {searchOpen && query ? (
                <div className="search-results">
                  {matches.length ? (
                    matches.map((i) => (
                      <button
                        key={i.entity_id}
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={() => choose(i)}
                      >
                        <strong>{i.entity_name}</strong>
                        <span>{i.entity_id}</span>
                      </button>
                    ))
                  ) : (
                    <p>No matching company in this workspace.</p>
                  )}
                </div>
              ) : null}
            </div>
            <button
              className="icon-button help-button"
              aria-label="Connection and setup help"
              onClick={() => setSettingsOpen(true)}
            >
              <CircleHelp size={18} />
            </button>
            <div className="avatar" title="Private local workspace">
              Q
            </div>
          </div>
        </header>
        <main id="workspace-main" className="main-content">
          <div className="page-eyebrow">
            <span className="eyebrow-line" />
            COMPANY RESEARCH
            <span className="eyebrow-spacer" />
            {demo ? (
              <span className="demo-indicator">
                <FlaskConical size={13} />
                SYNTHETIC DEMO
              </span>
            ) : (
              <span className="quiet-label">
                <Database size={12} />
                Your local evidence
              </span>
            )}
          </div>
          <div className="page-heading">
            <div>
              <h1>{companyTitle}</h1>
              <div className="company-meta">
                {selected ? (
                  <>
                    <span className="symbol-pill">
                      {demo
                        ? "ILLUSTRATIVE"
                        : selected.tickers?.[0] ||
                          selected.entity_id.replace(/^(IN|US):/, "")}
                    </span>
                    <span>
                      {demo
                        ? "Invented company"
                        : selected.market === "IN"
                          ? "Indian market"
                          : "US market"}
                    </span>
                    <span className="meta-dot">·</span>
                    <span>{currency}</span>
                    <span className="meta-dot">·</span>
                    <span>
                      {demo
                        ? "Demo evidence only"
                        : sourceRows.length
                          ? `${sourceRows.length} source${sourceRows.length === 1 ? "" : "s"} linked`
                          : "Awaiting financial evidence"}
                    </span>
                  </>
                ) : (
                  <span>
                    A calm place for financials, sources and better questions.
                  </span>
                )}
              </div>
            </div>
            <div className="heading-actions">
              {selected ? (
                <button className="button" onClick={exportResearch}>
                  <ArrowDownToLine size={15} />
                  Export
                </button>
              ) : null}
              {demo ? (
                <button className="button primary" onClick={openWorkspace}>
                  Open my workspace
                  <ArrowRight size={15} />
                </button>
              ) : (
                <button
                  className="button primary"
                  onClick={() => void sync()}
                  disabled={!selected || busy}
                >
                  <span className={busy ? "spin" : ""}>
                    <Activity size={15} />
                  </span>
                  {busy ? "Checking..." : "Sync filings"}
                </button>
              )}
            </div>
          </div>
          <div className="context-bar">
            <div className="context-tabs">
              <button
                className={period === "quarterly" ? "selected" : ""}
                onClick={() => setPeriod("quarterly")}
              >
                Quarterly
              </button>
              <button
                className={period === "annual" ? "selected" : ""}
                onClick={() => setPeriod("annual")}
              >
                Annual
              </button>
            </div>
            <div className="context-controls">
              <label className="compact-select">
                <span className="sr-only">Reporting basis</span>
                <select
                  disabled={demo}
                  value={basis}
                  onChange={(e) => {
                    setData(null);
                    setBasis(e.target.value);
                  }}
                >
                  <option value="consolidated">Consolidated</option>
                  <option value="standalone">Standalone</option>
                </select>
                <ChevronDown size={12} />
              </label>
              <label className="compact-select currency-select">
                <span className="sr-only">Currency</span>
                <select
                  disabled={demo}
                  value={currency}
                  onChange={(e) => {
                    setData(null);
                    setCurrency(e.target.value);
                  }}
                >
                  <option>USD</option>
                  <option>INR</option>
                </select>
                <ChevronDown size={12} />
              </label>
              <button
                className="asof-button"
                onClick={() => setSettingsOpen(true)}
              >
                <span className="connection-dot online" />
                {demo
                  ? "As of 1 Jun 2026"
                  : asOf
                    ? shortDate(asOf)
                    : "As of now"}
              </button>
            </div>
          </div>
          {demo ? (
            <div className="demo-banner">
              <FlaskConical size={15} />
              <span>
                You’re exploring invented data. No demo action changes your
                research database.
              </span>
              <button onClick={openWorkspace}>
                Use my data
                <ArrowRight size={13} />
              </button>
            </div>
          ) : null}
          {storedSynthetic ? (
            <div className="notice">
              <FlaskConical size={15} />
              <span>
                This company contains stored synthetic evidence. Actions save to
                the connected workspace.
              </span>
            </div>
          ) : null}
          {error ? (
            <div className="notice error" role="alert">
              <span>{error}</span>
              <button
                className="icon-button"
                aria-label="Dismiss error"
                onClick={() => setError("")}
              >
                <X size={15} />
              </button>
            </div>
          ) : null}
          {notice ? (
            <div className="notice success" role="status">
              {notice}
              <button
                className="icon-button"
                aria-label="Dismiss message"
                onClick={() => setNotice("")}
              >
                <X size={15} />
              </button>
            </div>
          ) : null}
          {loading && !demo ? (
            <LoadingView />
          ) : !selected ? (
            <Welcome
              configured={Boolean(workspace?.configured)}
              connected={Boolean(connected)}
              message={workspace?.error?.message}
              onDemo={openDemo}
              onAdd={() => setAddOpen(true)}
              onSettings={() => setSettingsOpen(true)}
            />
          ) : busy && !financials ? (
            <LoadingView />
          ) : tab === "overview" ? (
            <>
              <div className="stat-grid">
                {[
                  "revenue",
                  "net_income",
                  "operating_cash_flow",
                  "free_cash_flow",
                ].map((metric) => (
                  <StatCard
                    key={metric}
                    metric={metric}
                    data={financials}
                    period={period}
                    currency={currency}
                    onEvidence={setEvidence}
                  />
                ))}
              </div>
              <div className="overview-grid">
                <div className="overview-primary">
                  <PerformanceChart
                    data={financials}
                    period={period}
                    currency={currency}
                  />
                  <FinancialTable
                    data={financials}
                    period={period}
                    currency={currency}
                    compact
                    onEvidence={setEvidence}
                    onViewAll={() => go("financials")}
                  />
                  <SourcesCard
                    rows={sourceRows}
                    demo={demo}
                    onEvidence={setEvidence}
                    onViewAll={() => go("filings")}
                  />
                </div>
                <aside className="overview-aside">
                  <ThesisSummary
                    demo={demo}
                    theses={data?.theses || []}
                    onOpen={() => go("thesis")}
                  />
                  <EvidenceHealth
                    demo={demo}
                    data={financials}
                    system={workspace?.system}
                    sourceStatus={data?.sourceStatus}
                    onOpen={() => go("filings")}
                  />
                  <div className="research-note">
                    <span className="note-number">01 / RESEARCH NOTE</span>
                    <h3>
                      Keep the source.
                      <br />
                      Question the assumption.
                    </h3>
                    <p>
                      Every figure has a trail. Every thesis should have a
                      condition that could change your mind.
                    </p>
                    <button onClick={() => go("thesis")}>
                      Build a checkpoint
                      <ArrowUpRight size={15} />
                    </button>
                  </div>
                </aside>
              </div>
            </>
          ) : tab === "financials" ? (
            <>
              <PerformanceChart
                data={financials}
                period={period}
                currency={currency}
              />
              <FinancialTable
                data={financials}
                period={period}
                currency={currency}
                onEvidence={setEvidence}
              />
            </>
          ) : (
            <ResearchPanels
              activeTab={tab}
              entityId={selected.entity_id}
              entityName={selected.entity_name}
              asOf={currentAsOf}
              basis={basis}
              currency={currency}
              financials={financials}
              demo={demo}
              live={!asOf && !demo}
              onRefresh={() => setRevision((n) => n + 1)}
            />
          )}
          {selected && financials?.warnings?.length ? (
            <details className="data-qualifications">
              <summary>
                <ShieldCheck size={14} />
                {financials.warnings.length} data qualification
                {financials.warnings.length === 1 ? "" : "s"}
                <ChevronDown size={13} />
              </summary>
              <ul>
                {financials.warnings.map((warning, index) => (
                  <li key={index}>{warning}</li>
                ))}
              </ul>
            </details>
          ) : null}
          <footer className="workspace-footer">
            <span>
              <span className="connection-dot" />
              Evidence-backed. Model-independent.
            </span>
            <span>Research inputs may be unverified.</span>
          </footer>
        </main>
      </div>
      {addOpen ? (
        <AddCompany
          demo={demo}
          onClose={() => setAddOpen(false)}
          onSaved={(issuer) => {
            setAddOpen(false);
            choose(issuer);
            setRevision((n) => n + 1);
          }}
        />
      ) : null}
      {settingsOpen ? (
        <Dialog
          title="Workspace & connection"
          onClose={() => setSettingsOpen(false)}
        >
          <div className="connection-card">
            <span className={`connection-dot ${connected ? "online" : ""}`} />
            <div>
              <strong>
                {connected
                  ? "Your local MCP is connected"
                  : "Connect your local MCP"}
              </strong>
              <p>
                Credentials stay on the server. They are never sent to your
                browser.
              </p>
            </div>
            <Wifi size={19} />
          </div>
          <div className="setup-steps">
            <h3>Start the workspace</h3>
            <p>
              From the repository, install the web dependencies, then use the
              local launcher:
            </p>
            <code>npm ci --prefix web</code>
            <code>python scripts/start_research_web.py</code>
            <p>
              The launcher reads your private research configuration. See{" "}
              <a
                href="https://github.com/paarths-collab/quant-brain-mcp/blob/feat/reliable-filing-sources/docs/nextjs-workspace.md"
                target="_blank"
                rel="noreferrer"
              >
                the setup guide
                <ArrowUpRight size={12} />
              </a>{" "}
              for first-time setup.
            </p>
          </div>
          <label className="field">
            Historical evidence cutoff (UTC)
            <input
              type="datetime-local"
              disabled={demo}
              value={asOf ? asOf.slice(0, 16) : ""}
              max={new Date().toISOString().slice(0, 16)}
              onChange={(e) => {
                setData(null);
                setAsOf(
                  e.target.value
                    ? new Date(`${e.target.value}:00Z`).toISOString()
                    : "",
                );
              }}
            />
            <span className="field-hint">
              Leave blank for now. Facts first observed after a historical
              cutoff remain excluded.
            </span>
          </label>
          <div className="settings-facts">
            <span>
              Transport<strong>Authenticated MCP / HTTP</strong>
            </span>
            <span>
              Models<strong>Any compatible MCP client</strong>
            </span>
            <span>
              Data location<strong>Your self-hosted backend</strong>
            </span>
          </div>
          <div className="dialog-actions">
            <button
              className="button"
              onClick={() => {
                setSettingsOpen(false);
                openDemo();
              }}
            >
              Explore demo
            </button>
            <button
              className="button primary"
              onClick={() => {
                setSettingsOpen(false);
                setRevision((n) => n + 1);
              }}
            >
              Refresh connection
              <ArrowRight size={14} />
            </button>
          </div>
        </Dialog>
      ) : null}
      {evidence ? (
        <Dialog title="Source evidence" onClose={() => setEvidence(null)}>
          <div className="evidence-value">
            <span className="eyebrow">{metricLabel(evidence.fact.metric)}</span>
            <h2>
              {money(
                evidence.normalized_value,
                evidence.fact.currency || currency,
                evidence.fact.kind,
              )}
            </h2>
            <p>
              {shortDate(evidence.fact.period_start)} —{" "}
              {shortDate(evidence.fact.period_end)}
            </p>
          </div>
          <div className="notice">
            {evidence.snapshot?.provider === "synthetic_example"
              ? "Invented demonstration evidence; there is no real source filing."
              : "Machine-extracted evidence remains unverified. A source hash establishes byte integrity, not an audit."}
          </div>
          {evidence.fact.missing_reason ? (
            <p className="notice">{evidence.fact.missing_reason}</p>
          ) : null}
          <dl className="evidence-list">
            <dt>Exact normalized value</dt>
            <dd className="mono">
              {evidence.normalized_value ?? "Not available"}{" "}
              {evidence.fact.currency}
            </dd>
            <dt>Source value & unit</dt>
            <dd>
              {evidence.fact.raw_value || evidence.fact.value}{" "}
              {evidence.fact.raw_unit || evidence.fact.scale}
            </dd>
            <dt>Reporting basis</dt>
            <dd>{evidence.fact.basis}</dd>
            <dt>Location in source</dt>
            <dd className="mono">{evidence.fact.source_locator}</dd>
            <dt>Available since (UTC)</dt>
            <dd>
              {evidence.fact.available_at
                ? shortDate(evidence.fact.available_at)
                : "Unknown"}
            </dd>
            <dt>Content hash</dt>
            <dd className="mono hash">
              {evidence.snapshot?.content_hash ||
                "No original document in demo"}
            </dd>
          </dl>
          {evidence.snapshot?.url ? (
            <a
              className="button primary source-link"
              href={safeUrl(evidence.snapshot.url)}
              target="_blank"
              rel="noreferrer"
            >
              Open original source
              <ArrowUpRight size={15} />
            </a>
          ) : null}
          <details className="evidence-details">
            <summary>Extraction provenance</summary>
            <p>
              {evidence.snapshot?.rights_policy ||
                "No additional provenance available."}
            </p>
            <code className="wrap-code">{evidence.fact.id}</code>
          </details>
        </Dialog>
      ) : null}
    </div>
  );
}

function StatCard({
  metric,
  data,
  period,
  currency,
  onEvidence,
}: {
  metric: string;
  data: CompanyFinancials | null;
  period: ReportingPeriod;
  currency: string;
  onEvidence: (r: FinancialRow) => void;
}) {
  const row = latest(data, metric, period),
    change = period === "quarterly" ? percentChange(data, metric) : null;
  return (
    <button
      className={`stat-card ${row ? "interactive" : ""}`}
      onClick={() => row && onEvidence(row)}
      disabled={!row}
    >
      <div className="stat-title">
        {metricLabel(metric)}
        <ArrowUpRight size={14} />
      </div>
      <div
        className={`stat-value ${row && Number(row.normalized_value) < 0 ? "negative" : ""}`}
      >
        {row ? money(row.normalized_value, row.fact.currency || currency) : "—"}
      </div>
      <div className="stat-detail">
        {change ? (
          <span
            className={`stat-change ${parseFloat(change) > 0 ? "positive" : parseFloat(change) < 0 ? "negative" : ""}`}
          >
            {parseFloat(change) > 0 ? "↗ " : ""}
            {change}
            <span> YoY</span>
          </span>
        ) : (
          <span>
            {row
              ? `${period === "quarterly" ? "3 months" : "Year"} · ${monthLabel(row.fact.period_end)}`
              : "No supported figure yet"}
          </span>
        )}
        <span
          className="stat-source-dot"
          title={row ? "Source attached" : "Additional evidence needed"}
        />
      </div>
    </button>
  );
}
function PerformanceChart({
  data,
  period,
  currency,
}: {
  data: CompanyFinancials | null;
  period: ReportingPeriod;
  currency: string;
}) {
  const [count, setCount] = useState(8);
  const revenue = rowsFor(data, "revenue", period)
      .filter(
        (r) =>
          r.normalized_value != null &&
          Number.isFinite(Number(r.normalized_value)),
      )
      .slice(-count),
    earnings = rowsFor(data, "net_income", period);
  const values = revenue.flatMap((r) => [
    Number(r.normalized_value) || 0,
    Number(
      earnings.find((e) => e.fact.period_end === r.fact.period_end)
        ?.normalized_value,
    ) || 0,
  ]);
  const top = Math.max(1, ...values) * 1.2,
    bottom = Math.min(0, ...values) * 1.2;
  const width = 800,
    height = 235,
    left = 65,
    right = 15,
    chartHeight = 180,
    y = (v: number) => 20 + ((top - v) / (top - bottom)) * chartHeight;
  const step = (width - left - right) / Math.max(revenue.length, 1),
    bar = Math.min(38, step * 0.32),
    ticks = 4;
  return (
    <section className="card performance-card">
      <div className="panel-header">
        <div>
          <h2>Reported performance</h2>
          <p>Reported revenue and net income across comparable periods.</p>
        </div>
        <label className="small-select">
          <span className="sr-only">Periods shown</span>
          <select
            value={count}
            onChange={(e) => setCount(Number(e.target.value))}
          >
            <option value={4}>Last 4 periods</option>
            <option value={8}>Last 8 periods</option>
            <option value={40}>All periods</option>
          </select>
          <ChevronDown size={12} />
        </label>
      </div>
      <div className="chart-legend">
        <span>
          <i className="legend-revenue" />
          Revenue
        </span>
        <span>
          <i className="legend-earnings" />
          Net income
        </span>
        <span className="legend-currency">{currency} · normalized amounts</span>
      </div>
      {revenue.length ? (
        <div className="chart-wrap">
          <svg
            viewBox={`0 0 ${width} ${height}`}
            role="img"
            aria-label={`${period} revenue and net income in ${currency}`}
          >
            {Array.from({ length: ticks + 1 }, (_, i) => {
              const value = bottom + ((top - bottom) * i) / ticks;
              return (
                <g key={i}>
                  <line
                    x1={left}
                    x2={width - right}
                    y1={y(value)}
                    y2={y(value)}
                    stroke="#edf0ef"
                    strokeDasharray={i ? "3 4" : undefined}
                  />
                  <text
                    x={left - 12}
                    y={y(value) + 4}
                    textAnchor="end"
                    className="chart-axis"
                  >
                    {money(String(value), currency)}
                  </text>
                </g>
              );
            })}
            {revenue.map((row, index) => {
              const income = earnings.find(
                  (e) => e.fact.period_end === row.fact.period_end,
                ),
                rev = Number(row.normalized_value),
                inc =
                  income?.normalized_value != null
                    ? Number(income.normalized_value)
                    : null,
                x = left + step * index + step / 2;
              return (
                <g key={row.fact.id}>
                  <title>{`${shortDate(row.fact.period_end)}: Revenue ${money(row.normalized_value, currency)}; Net income ${income ? money(income.normalized_value, currency) : "unavailable"}`}</title>
                  <rect
                    x={x - bar - 3}
                    y={Math.min(y(rev), y(0))}
                    width={bar}
                    height={Math.max(1, Math.abs(y(0) - y(rev)))}
                    rx={3}
                    fill={index === revenue.length - 1 ? "#354f49" : "#d9e3df"}
                  />
                  {inc != null ? (
                    <rect
                      x={x + 3}
                      y={Math.min(y(inc), y(0))}
                      width={bar}
                      height={Math.max(1, Math.abs(y(0) - y(inc)))}
                      rx={3}
                      fill={inc < 0 ? "#ba6c50" : "#a6c9b8"}
                    />
                  ) : null}
                  <text
                    x={x}
                    y={height - 8}
                    textAnchor="middle"
                    className="chart-axis"
                  >
                    {monthLabel(row.fact.period_end)}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>
      ) : (
        <div className="chart-empty">
          <BarChart3 size={29} />
          <strong>No comparable {period} history yet</strong>
          <p>Import supported reports to see source-linked financials here.</p>
        </div>
      )}
      <div className="chart-footnote">
        <span>
          <ShieldCheck size={12} />
          Reported figures · source extraction is unverified
        </span>
        <span>
          {revenue.length} period{revenue.length === 1 ? "" : "s"}
        </span>
      </div>
    </section>
  );
}
function FinancialTable({
  data,
  period,
  currency,
  compact = false,
  onEvidence,
  onViewAll,
}: {
  data: CompanyFinancials | null;
  period: ReportingPeriod;
  currency: string;
  compact?: boolean;
  onEvidence: (r: FinancialRow) => void;
  onViewAll?: () => void;
}) {
  const metrics = Array.from(
    new Set(
      (data?.rows || [])
        .filter((r) => periodOf(r) === period)
        .map((r) => r.fact.metric),
    ),
  )
    .sort((a, b) => {
      const order = [
        "revenue",
        "net_income",
        "operating_income",
        "operating_cash_flow",
        "free_cash_flow",
      ];
      return (
        (order.indexOf(a) < 0 ? 99 : order.indexOf(a)) -
        (order.indexOf(b) < 0 ? 99 : order.indexOf(b))
      );
    })
    .slice(0, compact ? 5 : 100);
  const dates = Array.from(
    new Set(
      (data?.rows || [])
        .filter((r) => periodOf(r) === period)
        .map((r) => r.fact.period_end),
    ),
  )
    .sort()
    .slice(-4);
  return (
    <section className="card financial-table-card">
      <div className="panel-header">
        <div>
          <h2>Financial snapshot</h2>
          <p>
            {period === "quarterly" ? "Quarterly" : "Annual"} results ·{" "}
            {currency}
          </p>
        </div>
        {onViewAll ? (
          <button className="text-button" onClick={onViewAll}>
            View financials
            <ArrowUpRight size={14} />
          </button>
        ) : (
          <span className="badge">{metrics.length} metrics</span>
        )}
      </div>
      {metrics.length ? (
        <div className="table-wrap">
          <table className="data-table financial-table">
            <thead>
              <tr>
                <th>Metric</th>
                {dates.map((date) => (
                  <th key={date}>{monthLabel(date)}</th>
                ))}
                <th className="source-column">Evidence</th>
              </tr>
            </thead>
            <tbody>
              {metrics.map((metric) => (
                <tr key={metric}>
                  <td>{metricLabel(metric)}</td>
                  {dates.map((date) => {
                    const row = (data?.rows || []).find(
                      (r) =>
                        r.fact.metric === metric &&
                        r.fact.period_end === date &&
                        periodOf(r) === period,
                    );
                    return (
                      <td key={date}>
                        {row ? (
                          <button
                            className={`value-button ${Number(row.normalized_value) < 0 ? "negative" : ""}`}
                            title={`Exact value: ${row.normalized_value} ${row.fact.currency}`}
                            onClick={() => onEvidence(row)}
                          >
                            {money(
                              row.normalized_value,
                              row.fact.currency || currency,
                              row.fact.kind,
                            )}
                          </button>
                        ) : (
                          "—"
                        )}
                      </td>
                    );
                  })}
                  <td className="source-column">
                    <button
                      className="evidence-button"
                      aria-label={`View ${metricLabel(metric)} source`}
                      onClick={() => {
                        const r = latest(data, metric, period);
                        if (r) onEvidence(r);
                      }}
                    >
                      <FileText size={14} />
                      <ArrowUpRight size={11} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="small-empty">
          <FileText size={22} />
          <p>No supported {period} financials in this currency and basis.</p>
        </div>
      )}
      <div className="table-footer">
        <span>
          Display amounts are abbreviated. Select a value for exact units and
          source.
        </span>
      </div>
    </section>
  );
}
function SourcesCard({
  rows,
  demo,
  onEvidence,
  onViewAll,
}: {
  rows: FinancialRow[];
  demo: boolean;
  onEvidence: (r: FinancialRow) => void;
  onViewAll: () => void;
}) {
  return (
    <section className="card sources-card">
      <div className="panel-header">
        <div>
          <h2>Recent evidence</h2>
          <p>The documents behind your numbers.</p>
        </div>
        <button className="text-button" onClick={onViewAll}>
          All sources
          <ArrowUpRight size={14} />
        </button>
      </div>
      {rows.slice(0, 3).map((row) => (
        <button
          key={row.snapshot?.id || row.fact.source_id}
          className="source-row"
          onClick={() => onEvidence(row)}
        >
          <span className="document-icon">
            <FileText size={18} />
          </span>
          <div>
            <strong>
              {demo || row.snapshot?.provider === "synthetic_example"
                ? "Synthetic financial statement"
                : `Financial results · ${monthLabel(row.fact.period_end)}`}
            </strong>
            <p>
              {demo || row.snapshot?.provider === "synthetic_example"
                ? "Invented example"
                : row.snapshot?.provider?.replaceAll("_", " ") ||
                  "Source supplied by caller"}
              <span> · </span>
              {row.fact.available_at
                ? shortDate(row.fact.available_at)
                : "Availability unknown"}
            </p>
          </div>
          <span
            className={`badge ${demo || row.snapshot?.provider === "synthetic_example" ? "amber" : ""}`}
          >
            {demo || row.snapshot?.provider === "synthetic_example"
              ? "Synthetic"
              : "Source linked"}
          </span>
          <ArrowUpRight size={15} />
        </button>
      ))}
      {!rows.length ? (
        <div className="small-empty">
          No financial source has been imported for this company.
        </div>
      ) : null}
    </section>
  );
}
function ThesisSummary({
  demo,
  theses,
  onOpen,
}: {
  demo: boolean;
  theses: Record<string, unknown>[];
  onOpen: () => void;
}) {
  return (
    <section className="card thesis-summary">
      <div className="panel-header">
        <h2>Thesis watch</h2>
        <Target size={17} />
      </div>
      <p className="aside-description">Track the assumptions that matter.</p>
      {demo ? (
        <>
          <button className="thesis-preview" onClick={onOpen}>
            <span className="check-circle">
              <Check size={12} />
            </span>
            <div>
              <strong>Revenue growth above 5%</strong>
              <span>9.1% YoY · assumption met</span>
            </div>
            <ArrowUpRight size={13} />
          </button>
          <button className="thesis-preview" onClick={onOpen}>
            <span className="pending-circle" />
            <div>
              <strong>Cash generation continues</strong>
              <span>Next disclosure needed</span>
            </div>
            <ArrowUpRight size={13} />
          </button>
        </>
      ) : theses.length ? (
        theses.slice(0, 3).map((thesis, index) => (
          <button
            className="thesis-preview"
            key={String(thesis.id || index)}
            onClick={onOpen}
          >
            <Target size={16} />
            <div>
              <strong>{String(thesis.title || "Saved hypothesis")}</strong>
              <span>Open checkpoint history</span>
            </div>
            <ArrowUpRight size={13} />
          </button>
        ))
      ) : (
        <div className="thesis-empty">
          <div className="thesis-illustration">
            <Target size={24} />
          </div>
          <strong>A thesis needs a test.</strong>
          <p>Save an assumption and see what the next filing changes.</p>
        </div>
      )}
      <button className="button full-width" onClick={onOpen}>
        <Plus size={14} />
        {theses.length || demo ? "Manage assumptions" : "Create a thesis"}
      </button>
      <div className="aside-footnote">
        Assumption checks, not investment ratings.
      </div>
    </section>
  );
}
function EvidenceHealth({
  demo,
  data,
  system,
  sourceStatus,
  onOpen,
}: {
  demo: boolean;
  data: CompanyFinancials | null;
  system?: Record<string, unknown>;
  sourceStatus?: Record<string, unknown>;
  onOpen: () => void;
}) {
  const worker = system?.filing_worker as { status?: string } | undefined;
  return (
    <section className="card evidence-health">
      <div className="panel-header">
        <h2>Workspace health</h2>
        <span className="health-dot" />
      </div>
      <div className="health-line">
        <span>Evidence</span>
        <strong>
          {demo
            ? "Synthetic"
            : data?.rows.length
              ? "Source attached"
              : "Not imported"}
        </strong>
      </div>
      <div className="health-line">
        <span>Extraction</span>
        <strong className="muted">
          {demo ? "Illustrative" : "Unverified"}
        </strong>
      </div>
      <div className="health-line">
        <span>Background worker</span>
        <strong>{demo ? "Demo only" : worker?.status || "Unknown"}</strong>
      </div>
      <div className="health-line">
        <span>Source checks</span>
        <strong>
          {demo
            ? "Not live"
            : sourceStatus?.last_successful_live_check_at
              ? "Available"
              : "Not established"}
        </strong>
      </div>
      <button className="text-button health-link" onClick={onOpen}>
        Review coverage & gaps
        <ArrowRight size={13} />
      </button>
    </section>
  );
}
function Welcome({
  configured,
  connected,
  message,
  onDemo,
  onAdd,
  onSettings,
}: {
  configured: boolean;
  connected: boolean;
  message?: string;
  onDemo: () => void;
  onAdd: () => void;
  onSettings: () => void;
}) {
  return (
    <section className="welcome-card">
      <div className="welcome-graphic">
        <div className="orbit orbit-one" />
        <div className="orbit orbit-two" />
        <div className="welcome-symbol">
          <Layers3 size={34} />
        </div>
        <span className="floating-fact fact-a">
          <FileText size={13} />
          Source attached
        </span>
        <span className="floating-fact fact-b">
          <Target size={13} />
          Assumption saved
        </span>
      </div>
      <span className="eyebrow">
        A RESEARCH WORKSPACE, BUILT AROUND EVIDENCE
      </span>
      <h2>
        From a company to a<br />
        clearer point of view.
      </h2>
      <p>
        Bring financials, filings and the assumptions behind your thesis
        together. Start with a company, or explore a complete illustrative
        workspace.
      </p>
      <div className="welcome-actions">
        <button
          className="button primary"
          onClick={connected ? onAdd : onSettings}
        >
          {connected
            ? "Add a company"
            : configured
              ? "Reconnect MCP"
              : "Connect local MCP"}
          <ArrowRight size={15} />
        </button>
        <button className="button" onClick={onDemo}>
          <FlaskConical size={15} />
          Explore demo
        </button>
      </div>
      {message ? <p className="setup-message">{message}</p> : null}
      <div className="welcome-features">
        <span>
          <ShieldCheck size={15} />
          Source-linked figures
        </span>
        <span>
          <Target size={15} />
          Saved assumptions
        </span>
        <span>
          <Activity size={15} />
          Any MCP client
        </span>
      </div>
    </section>
  );
}
function LoadingView() {
  return (
    <div className="loading-view" aria-label="Loading research" role="status">
      <div className="loading-heading">
        <Loader2 size={17} className="spin" />
        Reading your research workspace
      </div>
      <div className="stat-grid">
        {[0, 1, 2, 3].map((i) => (
          <div className="skeleton-card" key={i}>
            <i />
            <b />
            <i />
          </div>
        ))}
      </div>
      <div className="skeleton-chart" />
    </div>
  );
}
function Dialog({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className="dialog"
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose();
      }}
    >
      <div className="dialog-header">
        <h2>{title}</h2>
        <button
          className="icon-button"
          aria-label="Close dialog"
          onClick={onClose}
        >
          <X size={19} />
        </button>
      </div>
      <div className="dialog-content">{children}</div>
    </dialog>
  );
}
function AddCompany({
  demo,
  onClose,
  onSaved,
}: {
  demo: boolean;
  onClose: () => void;
  onSaved: (i: Issuer) => void;
}) {
  const [market, setMarket] = useState("IN"),
    [name, setName] = useState(""),
    [symbol, setSymbol] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [results, setResults] = useState<Issuer[]>([]);
  async function lookup() {
    setBusy(true);
    setError("");
    try {
      const result = await callTool<{ issuers: Issuer[] }>(
        "lookup_listed_companies",
        { market, query: name || symbol, limit: 8 },
      );
      setResults(result.issuers);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (demo) return;
    setBusy(true);
    setError("");
    const id =
      market === "US"
        ? `US:${symbol.replace(/^US:/, "").padStart(10, "0")}`
        : `IN:${symbol.replace(/^IN:/, "").toUpperCase()}`;
    const issuer = { entity_id: id, entity_name: name, market };
    try {
      await callTool("register_companies", { companies: [issuer] });
      onSaved(issuer);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title="Add a company" onClose={onClose}>
      <p className="muted dialog-intro">
        Start a research record. Listing metadata alone does not add financial
        facts.
      </p>
      {error ? (
        <div className="notice error" role="alert">
          {error}
        </div>
      ) : null}
      <form onSubmit={save}>
        <div className="field-grid">
          <label className="field">
            Market
            <select value={market} onChange={(e) => setMarket(e.target.value)}>
              <option value="IN">India</option>
              <option value="US">United States</option>
            </select>
          </label>
          <label className="field">
            {market === "US" ? "SEC CIK" : "Company symbol"}
            <input
              required
              value={symbol}
              onChange={(e) => setSymbol(e.target.value)}
              placeholder={market === "US" ? "0000320193" : "TCS"}
            />
          </label>
        </div>
        <label className="field">
          Company name
          <input
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Full issuer name"
          />
        </label>
        <div className="lookup-row">
          <button
            type="button"
            className="text-button"
            onClick={() => void lookup()}
            disabled={busy || (!name && !symbol) || demo}
          >
            <Search size={14} />
            Search official directory
          </button>
          <span>Subject to source access and permissions</span>
        </div>
        {results.length ? (
          <div className="directory-results">
            {results.map((issuer) => (
              <button
                type="button"
                key={issuer.entity_id}
                onClick={() => {
                  setName(issuer.entity_name);
                  setSymbol(issuer.entity_id.split(":")[1]);
                  setResults([]);
                }}
              >
                <strong>{issuer.entity_name}</strong>
                <span>{issuer.entity_id}</span>
              </button>
            ))}
          </div>
        ) : null}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>
            Cancel
          </button>
          <button className="button primary" disabled={busy || demo}>
            {busy ? <Loader2 className="spin" size={15} /> : <Plus size={15} />}
            Add company
          </button>
        </div>
      </form>
    </Dialog>
  );
}
function uniqueSources(data: CompanyFinancials | null) {
  const sources = new Map<string, FinancialRow>();
  for (const row of [...(data?.rows || [])].sort((a, b) =>
    b.fact.period_end.localeCompare(a.fact.period_end),
  ))
    if (!sources.has(row.fact.source_id)) sources.set(row.fact.source_id, row);
  return Array.from(sources.values());
}
function safeUrl(value: string) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password
      ? value
      : undefined;
  } catch {
    return undefined;
  }
}
