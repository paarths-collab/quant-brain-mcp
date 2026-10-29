"use client";

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import {
  ArrowDownToLine,
  ArrowRight,
  Check,
  FileUp,
  Plus,
  RefreshCw,
} from "lucide-react";
import { callTool } from "@/lib/api";
import type { CompanyFinancials } from "@/lib/types";
import {
  amount,
  formatNumber,
  friendlyStatus,
  humanize,
  isAnnualOrTtm,
  issuerIds,
  percent,
  previewAmount,
  scales,
  type Scale,
} from "./research/helpers";

export type ResearchPanelProps = {
  entityId: string;
  entityName: string;
  asOf: string;
  basis: string;
  currency: string;
  financials: CompanyFinancials | null;
  demo: boolean;
  live?: boolean;
  onRefresh: () => void;
};
export type ResearchTab =
  "thesis" | "screen" | "valuation" | "guidance" | "filings";
type Row = CompanyFinancials["rows"][number];
function cutoff(props: ResearchPanelProps): string {
  return props.live ? new Date().toISOString() : props.asOf;
}
function factPeriod(
  fact: Row["fact"] & { fiscal_convention?: string | null },
): string {
  if (fact.period_type === "instant") return "instant";
  if (fact.fiscal_convention?.startsWith("TTM:")) return "ttm";
  if (isAnnualOrTtm(fact)) return "annual";
  const days =
    (Date.parse(fact.period_end) - Date.parse(fact.period_start)) / 86400000 +
    1;
  if (
    (days >= 89 && days <= 92) ||
    (fact.fiscal_convention === "52_53_week" && (days === 91 || days === 98))
  )
    return "quarterly";
  return "unsupported";
}
type Rule = {
  id: string;
  label: string;
  baseline_fact_id: string;
  measure: string;
  operator: string;
  threshold: string;
};
type RuleResult = Rule & {
  status: string;
  value: string | null;
  unit: string;
  reason?: string;
  warnings?: string[];
  baseline_fact_id: string;
  observed_fact_id?: string;
  calculation?: unknown;
  evidence?: unknown[];
};
type Report = {
  status: string;
  assumptions: RuleResult[];
  warnings?: string[];
  coverage?: { total: number; evaluated: number; unknown: number };
};
type Thesis = {
  id: string;
  title: string;
  entity_id: string;
  hypothesis?: string;
  assumptions: Rule[];
};
type ThesisDetail = {
  thesis: Thesis;
  latest?: { report: Report } | null;
  checkpoints?: unknown[];
};
type Criterion = {
  metric: string;
  operator?: string;
  status: string;
  value: string | null;
  threshold?: string;
  unit?: string;
  reason?: string;
  period_end?: string;
  source_fact_ids?: string[];
};
type Screening = {
  companies: { entity_id: string; status: string; criteria: Criterion[] }[];
  warnings?: string[];
};
type Peers = {
  rows: { entity_id: string; metrics: Criterion[] }[];
  warnings?: string[];
};
type Valuation = {
  currency: string;
  scenarios: {
    name: string;
    enterprise_value: string | null;
    equity_value: string;
    per_share: string;
    growth_rate: string;
    terminal_present_value: string;
    flows: { year: number; projected_flow: string; present_value: string }[];
    implied_growth?: { status: string; value: string | null };
  }[];
  warnings?: string[];
};
type GuidanceReview = {
  entries: {
    guidance: {
      metric: string;
      period_start: string;
      period_end: string;
      lower: string;
      upper: string;
      currency?: string;
      kind?: string;
      scale: string;
      statement?: string;
    };
    status: string;
    reason?: string;
    actual?: Row;
  }[];
  warnings?: string[];
};
type SourceHealth = {
  latest_reported_period?: string | null;
  last_check?: { status?: string; checked_at?: string };
  documents?: unknown[];
  warnings?: string[];
  [key: string]: unknown;
};

async function tool<T>(
  name: string,
  args: Record<string, unknown>,
): Promise<T> {
  const result = await callTool<T>(name, args);
  if (
    result &&
    typeof result === "object" &&
    "error" in result &&
    typeof result.error === "string"
  )
    throw new Error(result.error);
  return result;
}
function useAction() {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  async function run(label: string, action: () => Promise<void>) {
    setBusy(label);
    setError("");
    setSuccess("");
    try {
      await action();
    } catch (problem) {
      setError(
        problem instanceof Error
          ? problem.message
          : "The request could not be completed. Try again.",
      );
    } finally {
      setBusy("");
    }
  }
  return { busy, error, success, setSuccess, run };
}
function Field({
  label,
  help,
  children,
}: {
  label: string;
  help?: string;
  children: ReactNode;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {help && <small className="muted">{help}</small>}
    </label>
  );
}
function ScaleSelect({
  value,
  onChange,
  disabled,
}: {
  value: Scale;
  onChange: (value: Scale) => void;
  disabled?: boolean;
}) {
  return (
    <select
      value={value}
      onChange={(event) => onChange(event.target.value as Scale)}
      disabled={disabled}
    >
      {Object.keys(scales).map((scale) => (
        <option key={scale} value={scale}>
          {humanize(scale)}
        </option>
      ))}
    </select>
  );
}
function Feedback({ state }: { state: ReturnType<typeof useAction> }) {
  return (
    <>
      {state.error && (
        <div className="notice error" role="alert">
          {state.error}
        </div>
      )}
      {state.success && (
        <div className="notice success" role="status">
          <Check size={15} /> {state.success}
        </div>
      )}
      {state.busy && (
        <p className="muted" role="status">
          {state.busy}…
        </p>
      )}
    </>
  );
}
function Warnings({ values }: { values?: string[] }) {
  return values?.length ? (
    <div className="notice">
      {values.map((value, index) => (
        <p key={index}>{value}</p>
      ))}
    </div>
  ) : null;
}
function DemoNotice() {
  return (
    <div className="notice">
      Illustrative sample · Forms are available to explore. Saving, live checks
      and network actions are disabled in demo mode.
    </div>
  );
}
function Evidence({ value }: { value: unknown }) {
  return (
    <details className="evidence-details">
      <summary>View source evidence and exact calculation</summary>
      <pre>{JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}
function Status({ value }: { value: string }) {
  return (
    <span className={`badge status-${value}`}>{friendlyStatus(value)}</span>
  );
}
function factLabel(row: Row) {
  const days =
    (Date.parse(row.fact.period_end) - Date.parse(row.fact.period_start)) /
      86400000 +
    1;
  const period =
    row.fact.period_type === "instant"
      ? "Point in time"
      : isAnnualOrTtm(row.fact)
        ? "Annual / TTM"
        : days >= 89 && days <= 98
          ? "Quarterly"
          : "Duration";
  return `${humanize(row.fact.metric)} · ${period} · ${row.fact.period_start} – ${row.fact.period_end} · ${row.fact.currency || row.fact.kind} ${row.fact.scale}`;
}
function AmountPreview({
  value,
  scale,
  unit,
}: {
  value: string;
  scale: Scale;
  unit: string;
}) {
  return (
    <p className="muted">
      Saved threshold: {previewAmount(value, scale)} {unit}
    </p>
  );
}
function SectionTitle({
  eyebrow,
  title,
  children,
}: {
  eyebrow: string;
  title: string;
  children: ReactNode;
}) {
  return (
    <div className="panel-header">
      <div>
        <p className="eyebrow">{eyebrow}</p>
        <h2>{title}</h2>
        <p className="muted">{children}</p>
      </div>
    </div>
  );
}

export function ResearchPanels({
  activeTab,
  ...props
}: ResearchPanelProps & { activeTab: ResearchTab }) {
  const key = `${props.entityId}:${props.asOf}:${props.basis}:${props.currency}:${props.demo}:${props.live}:${activeTab}`;
  const panels = {
    thesis: ThesisPanel,
    screen: ScreeningPanel,
    valuation: ValuationPanel,
    guidance: GuidancePanel,
    filings: FilingsPanel,
  };
  const Panel = panels[activeTab];
  return <Panel key={key} {...props} />;
}

export function ThesisPanel(props: ResearchPanelProps) {
  const rows = (props.financials?.rows || []).filter(
    (row) => row.fact.value !== null && row.fact.value !== undefined,
  );
  const [list, setList] = useState<Thesis[]>([]);
  const [detail, setDetail] = useState<ThesisDetail | null>(null);
  const [selected, setSelected] = useState("");
  const [observations, setObservations] = useState<Record<string, string>>({});
  const [title, setTitle] = useState("");
  const [hypothesis, setHypothesis] = useState("");
  const [baselineChoice, setBaseline] = useState("");
  const baselineId = rows.some((row) => row.fact.id === baselineChoice)
    ? baselineChoice
    : rows[0]?.fact.id || "";
  const [measure, setMeasure] = useState("value");
  const [operator, setOperator] = useState("gte");
  const [threshold, setThreshold] = useState("0");
  const [scaleChoice, setScale] = useState<Scale | null>(null);
  const [interval, setInterval] = useState("60");
  const action = useAction();
  const baseline = rows.find((row) => row.fact.id === baselineId);
  const scalable =
    measure !== "pct_change" &&
    ["monetary", "count"].includes(baseline?.fact.kind || "");
  const scale =
    scaleChoice ??
    (baseline?.fact.scale && baseline.fact.scale in scales
      ? (baseline.fact.scale as Scale)
      : "ones");
  const actualScale = scalable ? scale : "ones";
  const unit =
    measure === "pct_change"
      ? "percent change"
      : baseline?.fact.kind === "monetary"
        ? `${baseline.fact.currency} ones`
        : baseline?.fact.kind === "percent"
          ? "percentage points"
          : baseline?.fact.kind === "per_share"
            ? `${baseline.fact.currency}/share`
            : baseline?.fact.kind || "units";
  async function readList() {
    const result = await tool<{ theses: Thesis[] }>("list_theses", {
      limit: 100,
    });
    const matches = result.theses.filter(
      (item) => item.entity_id === props.entityId,
    );
    setList(matches);
    return matches;
  }
  useEffect(() => {
    if (!props.demo && props.entityId)
      void action.run("Loading saved theses", async () => {
        await readList();
      });
  }, []); // Remounted when research context changes.
  async function choose(id: string) {
    setSelected(id);
    setObservations({});
    setDetail(null);
    if (id)
      await action.run("Loading thesis", async () => {
        setDetail(
          await tool<ThesisDetail>("get_thesis", {
            thesis_id: id,
            history_limit: 10,
          }),
        );
      });
  }
  function create(event: FormEvent) {
    event.preventDefault();
    if (props.demo) return;
    void action.run("Saving thesis", async () => {
      const result = await tool<ThesisDetail>("create_thesis", {
        entity_id: props.entityId,
        title,
        hypothesis,
        assumptions: [
          {
            id: "rule-1",
            label: `${humanize(baseline?.fact.metric || "")} ${measure}`,
            baseline_fact_id: baselineId,
            measure,
            operator,
            threshold: amount(threshold, actualScale),
          },
        ],
        as_of: cutoff(props),
      });
      await readList();
      setSelected(result.thesis.id);
      setDetail(result);
      action.setSuccess(
        "Thesis saved with its original baseline and normalized threshold.",
      );
    });
  }
  const report = detail?.latest?.report;
  const demoGrowth = props.financials?.comparisons?.find(
    (item) => item.metric === "revenue" && item.period === "yoy",
  )?.calculation?.value;
  return (
    <section className="research-panel">
      <SectionTitle eyebrow="THESIS WATCH" title="Make assumptions measurable">
        Save a baseline, choose your rule, and follow the evidence as new
        results arrive.
      </SectionTitle>
      {props.demo && <DemoNotice />}
      <Feedback state={action} />
      <div className="card">
        <h3>New research rule</h3>
        <form onSubmit={create}>
          <div className="field-grid">
            <Field label="Thesis title">
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Revenue remains above the selected floor"
                required
                maxLength={200}
              />
            </Field>
            <Field label="Baseline fact">
              <select
                value={baselineId}
                required
                onChange={(e) => {
                  setBaseline(e.target.value);
                  const row = rows.find((r) => r.fact.id === e.target.value);
                  setScale(
                    row && row.fact.scale in scales
                      ? (row.fact.scale as Scale)
                      : "ones",
                  );
                }}
              >
                {!rows.length && <option value="">No eligible facts</option>}
                {rows.map((row) => (
                  <option key={row.fact.id} value={row.fact.id}>
                    {factLabel(row)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Measure">
              <select
                value={measure}
                onChange={(e) => setMeasure(e.target.value)}
              >
                <option value="value">Reported value</option>
                <option value="pct_change">Change from baseline (%)</option>
                <option value="difference">Difference from baseline</option>
              </select>
            </Field>
            <Field label="Direction">
              <select
                value={operator}
                onChange={(e) => setOperator(e.target.value)}
              >
                <option value="gte">At least</option>
                <option value="lte">At most</option>
              </select>
            </Field>
            <Field label={`Threshold · ${unit}`}>
              <input
                value={threshold}
                onChange={(e) => setThreshold(e.target.value)}
                inputMode="decimal"
                required
              />
            </Field>
            <Field label="Threshold scale">
              <ScaleSelect
                value={actualScale}
                onChange={setScale}
                disabled={!scalable}
              />
            </Field>
          </div>
          <Field label="Research hypothesis">
            <textarea
              value={hypothesis}
              onChange={(e) => setHypothesis(e.target.value)}
              placeholder="Explain the assumption you want to track."
              required
              rows={2}
              maxLength={2000}
            />
          </Field>
          <AmountPreview value={threshold} scale={actualScale} unit={unit} />
          <button
            className="button primary"
            disabled={
              props.demo || !!action.busy || !baselineId || !props.entityId
            }
          >
            <Plus size={15} /> Save thesis
          </button>
        </form>
      </div>
      <div className="card">
        <div className="panel-header">
          <h3>Saved theses</h3>
          <button
            className="button quiet"
            disabled={props.demo || !!action.busy || !props.entityId}
            onClick={() =>
              void action.run("Refreshing theses", async () => {
                await readList();
              })
            }
          >
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
        {props.demo ? (
          <>
            <p className="muted">
              Illustrative {props.entityName} quarterly revenue rule · at least
              5% year-on-year growth. The demo observation is{" "}
              {formatNumber(demoGrowth)}%.
            </p>
            <Status
              value={
                demoGrowth !== undefined && Number(demoGrowth) >= 5
                  ? "holding"
                  : "incomplete"
              }
            />
          </>
        ) : (
          <Field label="Choose a thesis">
            <select
              value={selected}
              onChange={(e) => void choose(e.target.value)}
              disabled={!!action.busy}
            >
              <option value="">
                {list.length
                  ? "Select a saved thesis"
                  : "No saved theses for this company"}
              </option>
              {list.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.title}
                </option>
              ))}
            </select>
          </Field>
        )}
        {detail && (
          <>
            <p>{detail.thesis.hypothesis}</p>
            <div className="field-grid">
              {detail.thesis.assumptions.map((rule) => {
                const base = rows.find(
                  (row) => row.fact.id === rule.baseline_fact_id,
                )?.fact;
                const candidates = rows.filter(
                  ({ fact }) =>
                    base &&
                    fact.metric === base.metric &&
                    fact.currency === base.currency &&
                    fact.basis === base.basis &&
                    fact.kind === base.kind &&
                    fact.period_type === base.period_type &&
                    fact.metric_definition === base.metric_definition &&
                    factPeriod(fact) !== "unsupported" &&
                    factPeriod(fact) === factPeriod(base) &&
                    fact.period_end > base.period_end &&
                    (base.period_type !== "duration" ||
                      factPeriod(base) === "ttm" ||
                      fact.period_start > base.period_end),
                );
                return (
                  <Field
                    key={rule.id}
                    label={`${rule.label} · ${rule.operator === "gte" ? "≥" : "≤"} ${rule.threshold} normalized units`}
                    help="Choose a newer compatible fact; omitted observations stay unknown."
                  >
                    <select
                      value={observations[rule.id] || ""}
                      onChange={(e) =>
                        setObservations({
                          ...observations,
                          [rule.id]: e.target.value,
                        })
                      }
                    >
                      <option value="">No observation · unknown</option>
                      {candidates.map((row) => (
                        <option key={row.fact.id} value={row.fact.id}>
                          {factLabel(row)}
                        </option>
                      ))}
                    </select>
                  </Field>
                );
              })}
            </div>
            <div className="panel-actions">
              <button
                className="button primary"
                disabled={!!action.busy || props.demo}
                onClick={() =>
                  void action.run("Evaluating selected evidence", async () => {
                    await tool("evaluate_thesis", {
                      thesis_id: selected,
                      observations: Object.entries(observations)
                        .filter(([, id]) => id)
                        .map(([assumption_id, fact_id]) => ({
                          assumption_id,
                          fact_id,
                        })),
                      as_of: cutoff(props),
                    });
                    setDetail(
                      await tool<ThesisDetail>("get_thesis", {
                        thesis_id: selected,
                        history_limit: 10,
                      }),
                    );
                    action.setSuccess("Evidence checkpoint saved.");
                  })
                }
              >
                Evaluate evidence <ArrowRight size={15} />
              </button>
            </div>
            {report && (
              <>
                <div className="panel-header">
                  <h3>Latest checkpoint</h3>
                  <Status value={report.status} />
                </div>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Rule</th>
                        <th>Observed</th>
                        <th>Threshold</th>
                        <th>Result</th>
                      </tr>
                    </thead>
                    <tbody>
                      {report.assumptions.map((rule) => (
                        <tr key={rule.id}>
                          <td>
                            {rule.label}
                            {rule.reason && (
                              <small className="muted">{rule.reason}</small>
                            )}
                          </td>
                          <td>
                            {formatNumber(rule.value)} {rule.unit}
                          </td>
                          <td>
                            {rule.operator === "gte" ? "≥" : "≤"}{" "}
                            {formatNumber(rule.threshold)}
                          </td>
                          <td>
                            <Status value={rule.status} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <Warnings values={report.warnings} />
                <Evidence value={detail} />
              </>
            )}
            <details>
              <summary>Watch future filings</summary>
              <p className="muted">
                Registration creates a watch. A separately configured worker
                must run to check new filings; no messages or orders are sent.
              </p>
              <Field label="Check interval (minutes)">
                <input
                  type="number"
                  min="15"
                  max="10080"
                  value={interval}
                  onChange={(e) => setInterval(e.target.value)}
                />
              </Field>
              <button
                className="button"
                disabled={!!action.busy || props.demo}
                onClick={() =>
                  void action.run("Registering filing watch", async () => {
                    await tool("watch_company_filings", {
                      entity_id: props.entityId,
                      thesis_id: selected,
                      interval_minutes: Number(interval),
                    });
                    action.setSuccess(
                      "Watch registered. Run the local filing worker to perform recurring checks.",
                    );
                  })
                }
              >
                Register watch
              </button>
            </details>
          </>
        )}
      </div>
    </section>
  );
}

const screenMetrics = [
  "revenue",
  "net_margin",
  "operating_margin",
  "cash_conversion",
  "revenue_growth_yoy",
  "debt_to_equity",
  "liabilities_to_equity",
];
export function ScreeningPanel(props: ResearchPanelProps) {
  const [ids, setIds] = useState(props.entityId);
  const [metric, setMetric] = useState("net_margin");
  const [period, setPeriod] = useState("annual");
  const [operator, setOperator] = useState("gte");
  const [threshold, setThreshold] = useState("10");
  const [scale, setScale] = useState<Scale>("million");
  const [screen, setScreen] = useState<Screening | null>(null);
  const [peers, setPeers] = useState<Peers | null>(null);
  const action = useAction();
  const money = metric === "revenue";
  const sample: Screening = {
    companies: [
      {
        entity_id: "EXAMPLE:ALPHA",
        status: "pass",
        criteria: [
          {
            metric: "net_margin",
            status: "pass",
            value: "18.4",
            threshold: "10",
            operator: "gte",
            unit: "percent",
          },
        ],
      },
      {
        entity_id: "EXAMPLE:BETA",
        status: "unknown",
        criteria: [
          {
            metric: "net_margin",
            status: "unknown",
            value: null,
            reason: "No compatible reported income fact",
          },
        ],
      },
    ],
  };
  const result = props.demo ? sample : screen;
  function submit(event: FormEvent) {
    event.preventDefault();
    if (props.demo) return;
    void action.run("Checking the selected rule", async () => {
      setScreen(
        await tool<Screening>("screen_companies", {
          entity_ids: issuerIds(ids),
          rules: [
            {
              id: "screen-1",
              metric,
              operator,
              threshold: amount(threshold, money ? scale : "ones"),
              period,
              basis: props.basis,
              currency: props.currency || undefined,
            },
          ],
          as_of: cutoff(props),
        }),
      );
    });
  }
  return (
    <section className="research-panel">
      <SectionTitle
        eyebrow="SCREEN & COMPARE"
        title="Compare the same question across companies"
      >
        Every result shows its rule, period and available evidence. Missing data
        stays unknown.
      </SectionTitle>
      {props.demo && <DemoNotice />}
      <Feedback state={action} />
      <div className="card">
        <form onSubmit={submit}>
          <Field
            label="Stored issuer IDs"
            help="Separate up to 25 registered IDs with commas, for example IN:RELIANCE, US:0000320193. These IDs must already have stored facts."
          >
            <textarea
              value={ids}
              onChange={(e) => setIds(e.target.value)}
              rows={2}
              required
            />
          </Field>
          <div className="field-grid">
            <Field label="Metric">
              <select
                value={metric}
                onChange={(e) => {
                  setMetric(e.target.value);
                  if (
                    ["debt_to_equity", "liabilities_to_equity"].includes(
                      e.target.value,
                    )
                  )
                    setPeriod("instant");
                  else if (period === "instant") setPeriod("annual");
                }}
              >
                {screenMetrics.map((value) => (
                  <option key={value} value={value}>
                    {humanize(value)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Reporting period">
              <select
                value={period}
                onChange={(e) => setPeriod(e.target.value)}
              >
                {["annual", "quarterly", "ttm", "instant"].map((value) => (
                  <option key={value} value={value}>
                    {humanize(value)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Direction">
              <select
                value={operator}
                onChange={(e) => setOperator(e.target.value)}
              >
                <option value="gte">At least</option>
                <option value="lte">At most</option>
              </select>
            </Field>
            <Field
              label={`Threshold · ${money ? props.currency : metric.includes("margin") || metric.includes("growth") ? "percent" : "ratio"}`}
            >
              <input
                value={threshold}
                onChange={(e) => setThreshold(e.target.value)}
                inputMode="decimal"
                required
              />
            </Field>
            {money && (
              <Field label="Amount scale">
                <ScaleSelect value={scale} onChange={setScale} />
              </Field>
            )}
          </div>
          {money && (
            <AmountPreview
              value={threshold}
              scale={scale}
              unit={`${props.currency} ones`}
            />
          )}
          <div className="panel-actions">
            <button
              className="button primary"
              disabled={props.demo || !!action.busy}
            >
              Run screen <ArrowRight size={15} />
            </button>
            <button
              type="button"
              className="button"
              disabled={props.demo || !!action.busy}
              onClick={() =>
                void action.run("Comparing stored financials", async () => {
                  setPeers(
                    await tool<Peers>("compare_peers", {
                      entity_ids: issuerIds(ids),
                      metrics: [...new Set([metric, "revenue", "net_margin"])],
                      as_of: cutoff(props),
                      period,
                      basis: props.basis,
                      currency: props.currency || undefined,
                    }),
                  );
                })
              }
            >
              Compare peers
            </button>
          </div>
        </form>
      </div>
      {result && (
        <div className="card">
          <div className="panel-header">
            <h3>
              {props.demo ? "Illustrative screen results" : "Screen results"}
            </h3>
            <span className="muted">{result.companies.length} companies</span>
          </div>
          {props.demo && (
            <p className="muted">
              Independent, fixed examples of pass and unknown results. These are
              not computed from the selected company or form inputs.
            </p>
          )}
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Company</th>
                  <th>Metric</th>
                  <th>Observed</th>
                  <th>Rule</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody>
                {result.companies.flatMap((company) =>
                  company.criteria.map((criterion, index) => (
                    <tr key={`${company.entity_id}-${index}`}>
                      <td>{company.entity_id}</td>
                      <td>{humanize(criterion.metric)}</td>
                      <td>
                        {formatNumber(criterion.value)} {criterion.unit}
                        <small className="muted">
                          {criterion.reason || criterion.period_end}
                        </small>
                      </td>
                      <td>
                        {criterion.operator === "gte"
                          ? "≥ "
                          : criterion.operator === "lte"
                            ? "≤ "
                            : ""}
                        {formatNumber(criterion.threshold)}
                      </td>
                      <td>
                        <Status value={criterion.status} />
                      </td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
          </div>
          <Warnings values={result.warnings} />
          {!props.demo && <Evidence value={result} />}
        </div>
      )}
      {peers && (
        <div className="card">
          <h3>Peer comparison</h3>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Company</th>
                  <th>Metric</th>
                  <th>Value</th>
                  <th>Period end</th>
                </tr>
              </thead>
              <tbody>
                {peers.rows.flatMap((row) =>
                  row.metrics.map((item) => (
                    <tr key={`${row.entity_id}-${item.metric}`}>
                      <td>{row.entity_id}</td>
                      <td>{humanize(item.metric)}</td>
                      <td>
                        {item.status === "available"
                          ? `${formatNumber(item.value)} ${item.unit || ""}`
                          : item.reason || "Unknown"}
                      </td>
                      <td>{item.period_end || "—"}</td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
          </div>
          <Warnings values={peers.warnings} />
          <Evidence value={peers} />
        </div>
      )}
    </section>
  );
}

export function ValuationPanel(props: ResearchPanelProps) {
  const eligible = [
    ...(props.financials?.rows || []),
    ...(props.financials?.ttm || []),
  ].filter(
    (row) =>
      ["free_cash_flow", "operating_cash_flow"].includes(row.fact.metric) &&
      row.fact.kind === "monetary" &&
      Number(row.normalized_value) > 0 &&
      isAnnualOrTtm(row.fact),
  );
  const [baseChoice, setBase] = useState("");
  const baseId = eligible.some((row) => row.fact.id === baseChoice)
    ? baseChoice
    : eligible[0]?.fact.id || "";
  const [cashBasis, setCashBasis] = useState("fcff");
  const [proxy, setProxy] = useState(false);
  const [shares, setShares] = useState("1");
  const [sharesScale, setSharesScale] = useState<Scale>("million");
  const [debt, setDebt] = useState("0");
  const [marketCap, setMarketCap] = useState("");
  const [moneyScale, setMoneyScale] = useState<Scale>("million");
  const [growth, setGrowth] = useState("5");
  const [discount, setDiscount] = useState("10");
  const [terminal, setTerminal] = useState("2");
  const [years, setYears] = useState("5");
  const [result, setResult] = useState<Valuation | null>(null);
  const action = useAction();
  const base = eligible.find((row) => row.fact.id === baseId);
  const currency = base?.fact.currency || props.currency;
  function submit(event: FormEvent) {
    event.preventDefault();
    if (props.demo) return;
    void action.run("Calculating your scenario", async () => {
      setResult(
        await tool<Valuation>("valuation_scenarios", {
          entity_id: props.entityId,
          base_fact_id: baseId,
          shares_outstanding: amount(shares, sharesScale),
          net_debt: amount(debt, moneyScale),
          market_cap: marketCap.trim()
            ? amount(marketCap, moneyScale)
            : undefined,
          scenarios: [
            {
              name: "User scenario",
              growth_rate: percent(growth),
              discount_rate: percent(discount),
              terminal_growth: percent(terminal),
              years: Number(years),
            },
          ],
          as_of: cutoff(props),
          cash_flow_basis: cashBasis,
          ocf_proxy: proxy,
        }),
      );
    });
  }
  return (
    <section className="research-panel">
      <SectionTitle
        eyebrow="VALUATION LAB"
        title="See what your assumptions imply"
      >
        Trace cash flow, discounting and terminal value. Scenario outputs are
        calculations, not forecasts.
      </SectionTitle>
      {props.demo && <DemoNotice />}
      <Feedback state={action} />
      <div className="card">
        <form onSubmit={submit}>
          <div className="field-grid">
            <Field label="Reported cash flow baseline">
              <select
                value={baseId}
                onChange={(e) => setBase(e.target.value)}
                required
              >
                {!eligible.length && (
                  <option value="">
                    No positive annual or TTM cash flow fact
                  </option>
                )}
                {eligible.map((row) => (
                  <option key={row.fact.id} value={row.fact.id}>
                    {factLabel(row)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Cash flow basis">
              <select
                value={cashBasis}
                onChange={(e) => setCashBasis(e.target.value)}
              >
                <option value="fcff">To the firm · subtract net debt</option>
                <option value="fcfe">To equity · no debt subtraction</option>
              </select>
            </Field>
            <Field label="Shares outstanding">
              <input
                value={shares}
                onChange={(e) => setShares(e.target.value)}
                inputMode="decimal"
                required
              />
            </Field>
            <Field label="Share count scale">
              <ScaleSelect value={sharesScale} onChange={setSharesScale} />
            </Field>
            <Field label={`Net debt · ${currency}`}>
              <input
                value={debt}
                onChange={(e) => setDebt(e.target.value)}
                inputMode="decimal"
                required
              />
            </Field>
            <Field label="Money scale">
              <ScaleSelect value={moneyScale} onChange={setMoneyScale} />
            </Field>
            <Field
              label={`Market cap · ${currency} (optional)`}
              help="Adds a reverse-DCF implied growth calculation."
            >
              <input
                value={marketCap}
                onChange={(e) => setMarketCap(e.target.value)}
                inputMode="decimal"
              />
            </Field>
            <Field label="Annual cash flow growth (%)">
              <input
                value={growth}
                onChange={(e) => setGrowth(e.target.value)}
                inputMode="decimal"
                required
              />
            </Field>
            <Field label="Discount rate (%)">
              <input
                value={discount}
                onChange={(e) => setDiscount(e.target.value)}
                inputMode="decimal"
                required
              />
            </Field>
            <Field label="Terminal growth (%)">
              <input
                value={terminal}
                onChange={(e) => setTerminal(e.target.value)}
                inputMode="decimal"
                required
              />
            </Field>
            <Field label="Projection years">
              <input
                type="number"
                min="1"
                max="20"
                value={years}
                onChange={(e) => setYears(e.target.value)}
                required
              />
            </Field>
          </div>
          <label className="checkbox-field">
            <input
              type="checkbox"
              checked={proxy}
              onChange={(e) => setProxy(e.target.checked)}
            />{" "}
            Use operating cash flow as an unadjusted proxy; capital expenditure
            is not deducted.
          </label>
          <div className="notice">
            <p>
              Shares: {previewAmount(shares, sharesScale)} count · Net debt:{" "}
              {previewAmount(debt, moneyScale)} {currency} ones
              {marketCap.trim()
                ? ` · Market cap: ${previewAmount(marketCap, moneyScale)} ${currency} ones`
                : ""}
            </p>
          </div>
          <button
            className="button primary"
            disabled={props.demo || !!action.busy || !baseId || !props.entityId}
          >
            Calculate scenario <ArrowRight size={15} />
          </button>
        </form>
      </div>
      {props.demo && (
        <div className="card">
          <p className="eyebrow">ILLUSTRATIVE CALCULATION</p>
          <h3>Follow every step of the model</h3>
          <p className="muted">
            A 100 million baseline growing at 5% produces a 105 million
            first-year cash flow. At a 10% discount rate, its present value is
            95.45 million. This fixed method example does not use the selected
            company or form inputs.
          </p>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Year</th>
                  <th>Projected cash flow</th>
                  <th>Present value</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>1</td>
                  <td>105.00 million</td>
                  <td>95.45 million</td>
                </tr>
                <tr>
                  <td>2</td>
                  <td>110.25 million</td>
                  <td>91.12 million</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      )}
      {result && (
        <div className="card">
          <Warnings values={result.warnings} />
          {result.scenarios.map((scenario) => (
            <div key={scenario.name}>
              <h3>{scenario.name}</h3>
              <div className="field-grid">
                <div>
                  <p className="muted">Scenario enterprise value</p>
                  <strong>
                    {formatNumber(scenario.enterprise_value)} {result.currency}
                  </strong>
                </div>
                <div>
                  <p className="muted">Scenario equity value</p>
                  <strong>
                    {formatNumber(scenario.equity_value)} {result.currency}
                  </strong>
                </div>
                <div>
                  <p className="muted">Scenario value per share</p>
                  <strong>
                    {formatNumber(scenario.per_share)} {result.currency}
                  </strong>
                </div>
              </div>
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Year</th>
                      <th>Projected cash flow · {result.currency}</th>
                      <th>Present value · {result.currency}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {scenario.flows.map((flow) => (
                      <tr key={flow.year}>
                        <td>{flow.year}</td>
                        <td>{formatNumber(flow.projected_flow)}</td>
                        <td>{formatNumber(flow.present_value)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="muted">
                Discounted terminal value:{" "}
                {formatNumber(scenario.terminal_present_value)}{" "}
                {result.currency}. All amounts above are currency ones.
              </p>
              {scenario.implied_growth && (
                <p>
                  Market-cap-implied annual growth:{" "}
                  {scenario.implied_growth.status === "solved"
                    ? `${formatNumber(Number(scenario.implied_growth.value) * 100)}%`
                    : "Outside the model’s search range"}
                </p>
              )}
            </div>
          ))}
          <Evidence value={result} />
        </div>
      )}
    </section>
  );
}

export function GuidancePanel(props: ResearchPanelProps) {
  const [metric, setMetric] = useState("revenue");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [lower, setLower] = useState("");
  const [upper, setUpper] = useState("");
  const [kind, setKind] = useState("monetary");
  const [scale, setScale] = useState<Scale>("million");
  const [url, setUrl] = useState("");
  const [locator, setLocator] = useState("");
  const [statement, setStatement] = useState("");
  const [published, setPublished] = useState(props.asOf);
  const [review, setReview] = useState<GuidanceReview | null>(null);
  const action = useAction();
  useEffect(() => {
    if (!props.demo && props.entityId)
      void action.run("Loading guidance review", async () => {
        setReview(
          await tool<GuidanceReview>("review_guidance", {
            entity_id: props.entityId,
            as_of: cutoff(props),
          }),
        );
      });
  }, []);
  function submit(event: FormEvent) {
    event.preventDefault();
    if (props.demo) return;
    void action.run("Recording sourced guidance", async () => {
      await tool("record_guidance", {
        entity_id: props.entityId,
        metric,
        period_start: start,
        period_end: end,
        lower,
        upper,
        kind,
        scale: kind === "monetary" ? scale : "ones",
        currency: kind === "monetary" ? props.currency : null,
        basis: props.basis,
        source: {
          snapshot: {
            id: crypto.randomUUID(),
            url,
            retrieved_at: new Date().toISOString(),
            published_at: requiredTimestamp(published),
          },
          locator,
        },
        statement,
        as_of: cutoff(props),
      });
      setReview(
        await tool<GuidanceReview>("review_guidance", {
          entity_id: props.entityId,
          as_of: cutoff(props),
        }),
      );
      action.setSuccess(
        props.live
          ? "Guidance saved with its source and reporting period."
          : "Guidance saved now. It will not appear retrospectively at this historical cutoff; switch to live to review it.",
      );
    });
  }
  const entries: GuidanceReview["entries"] | undefined = props.demo
    ? [
        {
          guidance: {
            metric: "revenue",
            period_start: "2025-01-01",
            period_end: "2025-12-31",
            lower: "440",
            upper: "500",
            currency: "USD",
            scale: "million",
            statement:
              "Illustrative revenue range, not a management statement.",
          },
          status: "unknown",
          reason: "This sample has no actual filing comparison.",
        },
      ]
    : review?.entries;
  return (
    <section className="research-panel">
      <SectionTitle
        eyebrow="GUIDANCE TRACKER"
        title="Keep the original statement in view"
      >
        Record a sourced range, then compare it with the same reported period
        and accounting basis.
      </SectionTitle>
      {props.demo && <DemoNotice />}
      <Feedback state={action} />
      <div className="card">
        <form onSubmit={submit}>
          <div className="field-grid">
            <Field label="Financial metric">
              <input
                value={metric}
                onChange={(e) => setMetric(e.target.value)}
                required
              />
            </Field>
            <Field label="Value kind">
              <select value={kind} onChange={(e) => setKind(e.target.value)}>
                <option value="monetary">Money</option>
                <option value="percent">Percentage</option>
                <option value="ratio">Ratio</option>
              </select>
            </Field>
            <Field label="Period start">
              <input
                type="date"
                value={start}
                onChange={(e) => setStart(e.target.value)}
                required
              />
            </Field>
            <Field label="Period end">
              <input
                type="date"
                value={end}
                onChange={(e) => setEnd(e.target.value)}
                required
              />
            </Field>
            <Field
              label={`Lower bound · ${kind === "monetary" ? props.currency : kind}`}
            >
              <input
                value={lower}
                onChange={(e) => setLower(e.target.value)}
                inputMode="decimal"
                required
              />
            </Field>
            <Field label="Upper bound">
              <input
                value={upper}
                onChange={(e) => setUpper(e.target.value)}
                inputMode="decimal"
                required
              />
            </Field>
            <Field label="Statement scale">
              <ScaleSelect
                value={kind === "monetary" ? scale : "ones"}
                onChange={setScale}
                disabled={kind !== "monetary"}
              />
            </Field>
            <Field label="Published at · ISO timestamp with timezone">
              <input
                value={published}
                onChange={(e) => setPublished(e.target.value)}
                required
              />
            </Field>
            <Field label="Source URL">
              <input
                type="url"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://company.example/investors/results"
                required
              />
            </Field>
            <Field label="Source location">
              <input
                value={locator}
                onChange={(e) => setLocator(e.target.value)}
                placeholder="Page 12, full-year outlook"
                required
              />
            </Field>
          </div>
          <Field label="Original statement">
            <textarea
              value={statement}
              onChange={(e) => setStatement(e.target.value)}
              rows={3}
              maxLength={2000}
              required
            />
          </Field>
          <AmountPreview
            value={lower}
            scale={kind === "monetary" ? scale : "ones"}
            unit={
              kind === "monetary"
                ? `${props.currency} ones · lower bound`
                : `${kind} · lower bound`
            }
          />
          <AmountPreview
            value={upper}
            scale={kind === "monetary" ? scale : "ones"}
            unit={
              kind === "monetary"
                ? `${props.currency} ones · upper bound`
                : `${kind} · upper bound`
            }
          />
          <p className="muted">
            Stored in {props.basis} basis. Attribution and source accuracy
            remain caller assertions.
          </p>
          <button
            className="button primary"
            disabled={props.demo || !!action.busy || !props.entityId}
          >
            <Plus size={15} /> Record guidance
          </button>
        </form>
      </div>
      <div className="card">
        <div className="panel-header">
          <h3>Guidance versus reported evidence</h3>
          <button
            className="button quiet"
            disabled={props.demo || !!action.busy || !props.entityId}
            onClick={() =>
              void action.run("Reviewing guidance", async () => {
                setReview(
                  await tool<GuidanceReview>("review_guidance", {
                    entity_id: props.entityId,
                    as_of: cutoff(props),
                  }),
                );
              })
            }
          >
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
        {entries?.length ? (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Metric / period</th>
                  <th>Sourced range</th>
                  <th>Reported actual</th>
                  <th>Result</th>
                  <th>Evidence note</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry, index) => (
                  <tr key={index}>
                    <td>
                      {humanize(entry.guidance.metric)}
                      <small className="muted">
                        {entry.guidance.period_start} –{" "}
                        {entry.guidance.period_end}
                      </small>
                    </td>
                    <td>
                      {formatNumber(entry.guidance.lower)}–
                      {formatNumber(entry.guidance.upper)}{" "}
                      {entry.guidance.currency || entry.guidance.kind}{" "}
                      {entry.guidance.scale}
                    </td>
                    <td>
                      {entry.actual
                        ? `${formatNumber(entry.actual.fact.value)} ${entry.actual.fact.currency || entry.actual.fact.kind} ${entry.actual.fact.scale}`
                        : "Not available"}
                    </td>
                    <td>
                      <Status value={entry.status} />
                    </td>
                    <td>
                      {entry.reason ||
                        entry.guidance.statement ||
                        "See source evidence"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted">
            No sourced guidance is available for this company at the selected
            cutoff.
          </p>
        )}
        {review && (
          <>
            <Warnings values={review.warnings} />
            <Evidence value={review} />
          </>
        )}
      </div>
    </section>
  );
}

async function fileBase64(file: File): Promise<string> {
  if (file.size > 5 * 1024 * 1024)
    throw new Error(
      "Choose a filing smaller than 5 MiB. Use the local import CLI for larger documents.",
    );
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () =>
      reject(new Error("The selected file could not be read."));
    reader.onload = () => {
      const content = String(reader.result);
      const comma = content.indexOf(",");
      if (comma < 0)
        reject(new Error("The selected file could not be encoded."));
      else resolve(content.slice(comma + 1));
    };
    reader.readAsDataURL(file);
  });
}
function requiredTimestamp(value: string) {
  if (
    !/(?:Z|[+-]\d{2}:\d{2})$/i.test(value) ||
    !Number.isFinite(Date.parse(value))
  )
    throw new Error(
      "Publication time must be a valid ISO timestamp with a timezone.",
    );
  return value;
}
export function FilingsPanel(props: ResearchPanelProps) {
  const [health, setHealth] = useState<SourceHealth | null>(null);
  const [receipt, setReceipt] = useState<Record<string, unknown> | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [sourceUrl, setSourceUrl] = useState("");
  const [published, setPublished] = useState(props.asOf);
  const [periodEnd, setPeriodEnd] = useState("");
  const [accession, setAccession] = useState("");
  const [currencyHint, setCurrencyHint] = useState("");
  const [feedUrl, setFeedUrl] = useState("");
  const [zone, setZone] = useState(
    props.entityId.startsWith("IN:") ? "Asia/Kolkata" : "America/New_York",
  );
  const [allowCache, setAllowCache] = useState(false);
  const action = useAction();
  const market = props.entityId.startsWith("IN:") ? "IN" : "US";
  async function readHealth() {
    const result = await tool<SourceHealth>("get_filing_source_status", {
      entity_id: props.entityId,
    });
    setHealth(result);
    return result;
  }
  useEffect(() => {
    if (!props.demo && props.entityId)
      void action.run("Loading source health", async () => {
        await readHealth();
      });
  }, []);
  function metadata() {
    return {
      entity_id: props.entityId,
      entity_name: props.entityName || props.entityId,
      market,
      available_at: requiredTimestamp(published),
      basis: props.basis,
      ...(accession.trim() ? { accession: accession.trim() } : {}),
      ...(currencyHint ? { currency_hint: currencyHint } : {}),
    };
  }
  function importFile(event: FormEvent) {
    event.preventDefault();
    if (props.demo) return;
    void action.run("Importing the selected filing", async () => {
      if (!file)
        throw new Error("Select a PDF, SEC JSON or Indian XBRL file first.");
      const documents = [
        {
          ...metadata(),
          content_base64: await fileBase64(file),
          ...(sourceUrl.trim() ? { source_url: sourceUrl.trim() } : {}),
        },
      ];
      const result = await tool<Record<string, unknown>>(
        "ingest_company_filings",
        { documents, as_of: cutoff(props) },
      );
      setReceipt(result);
      await readHealth();
      props.onRefresh();
      action.setSuccess(
        "Filing processed. Review imported facts and any refused or missing evidence below.",
      );
    });
  }
  function saveSource() {
    if (props.demo) return;
    void action.run("Saving the report source", async () => {
      if (!sourceUrl.startsWith("https://"))
        throw new Error("A report source must be an allowed HTTPS URL.");
      if (!/^\d{4}-\d{2}-\d{2}$/.test(periodEnd))
        throw new Error(
          "Enter the expected reporting period end before saving a report link.",
        );
      const current = await readHealth();
      const existing = (current.documents || [])
        .filter(
          (value): value is Record<string, unknown> =>
            !!value && typeof value === "object" && "url" in value,
        )
        .filter((value) => value.url !== sourceUrl.trim());
      if (existing.length >= 4)
        throw new Error(
          "Four report links are already configured. Review them before adding another source.",
        );
      const result = await tool<Record<string, unknown>>(
        "configure_filing_sources",
        {
          entity_id: props.entityId,
          documents: [
            ...existing,
            {
              ...metadata(),
              url: sourceUrl.trim(),
              expected_period_end: periodEnd,
            },
          ],
        },
      );
      setReceipt(result);
      await readHealth();
      action.setSuccess(
        "Report link saved. Other configured URLs were preserved; no filing was fetched.",
      );
    });
  }
  function configureFeed(event: FormEvent) {
    event.preventDefault();
    if (props.demo) return;
    void action.run("Saving the discovery feed", async () => {
      setReceipt(
        await tool<Record<string, unknown>>("configure_filing_feed", {
          entity_id: props.entityId,
          entity_name: props.entityName || props.entityId,
          market,
          feed_url: feedUrl,
          basis: props.basis,
          feed_timezone: zone || undefined,
          enabled: true,
        }),
      );
      await readHealth();
      action.setSuccess(
        "Discovery feed saved. A sync or configured worker must run to collect permitted filings.",
      );
    });
  }
  const documents = (health?.documents || []).filter(
    (value): value is Record<string, unknown> =>
      !!value && typeof value === "object",
  );
  return (
    <section className="research-panel">
      <SectionTitle
        eyebrow="FILINGS & SOURCES"
        title="Bring the source into the workspace"
      >
        Import a disclosure, retain its provenance, and keep retrieval dates
        separate from reported periods.
      </SectionTitle>
      {props.demo && <DemoNotice />}
      <Feedback state={action} />
      <div className="card">
        <div className="panel-header">
          <h3>Source health</h3>
          <button
            className="button quiet"
            disabled={props.demo || !!action.busy || !props.entityId}
            onClick={() =>
              void action.run("Refreshing source health", async () => {
                await readHealth();
              })
            }
          >
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
        <div className="field-grid">
          <div>
            <p className="muted">Latest reported period</p>
            <strong>
              {props.demo
                ? "Illustrative · 31 Dec 2025"
                : health?.latest_reported_period || "Not available"}
            </strong>
          </div>
          <div>
            <p className="muted">Last source check</p>
            <strong>
              {props.demo
                ? "Sample data · no live check"
                : health?.last_check?.status
                  ? humanize(health.last_check.status)
                  : "Not checked"}
            </strong>
          </div>
          <div>
            <p className="muted">Configured reports</p>
            <strong>{props.demo ? "0 · demo mode" : documents.length}</strong>
          </div>
        </div>
        {documents.length > 0 && (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Report URL</th>
                  <th>Expected period</th>
                  <th>Available at</th>
                </tr>
              </thead>
              <tbody>
                {documents.map((document, index) => (
                  <tr key={index}>
                    <td>{String(document.url || "—")}</td>
                    <td>{String(document.expected_period_end || "—")}</td>
                    <td>{String(document.available_at || "—")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <Warnings values={health?.warnings} />
        <label className="checkbox-field">
          <input
            type="checkbox"
            checked={allowCache}
            onChange={(e) => setAllowCache(e.target.checked)}
          />{" "}
          Allow explicitly labelled saved copies during an upstream outage.
        </label>
        <div className="panel-actions">
          <button
            className="button primary"
            disabled={props.demo || !!action.busy || !props.entityId}
            onClick={() =>
              void action.run("Syncing permitted filing sources", async () => {
                const result = await tool<Record<string, unknown>>(
                  "sync_company_filings",
                  {
                    entity_id: props.entityId,
                    as_of: cutoff(props),
                    allow_cached: allowCache,
                  },
                );
                setReceipt(result);
                await readHealth();
                props.onRefresh();
                action.setSuccess(
                  "Source check completed. Review its status and coverage before interpreting the results.",
                );
              })
            }
          >
            <RefreshCw size={15} /> Sync sources at selected cutoff
          </button>
        </div>
        <p className="muted">
          Sync contacts configured providers. Exchange automation requires
          operator-confirmed permission; uploaded documents remain usable
          without it.
        </p>
      </div>
      <div className="card">
        <h3>Import or configure a report</h3>
        <p className="muted">
          Company:{" "}
          {props.entityName || props.entityId || "Select a company first"} ·{" "}
          {props.basis} basis. Source associations are caller assertions.
        </p>
        <form onSubmit={importFile}>
          <div className="field-grid">
            <Field
              label="Filing file"
              help="PDF, SEC companyfacts JSON or Indian XBRL · up to 5 MiB."
            >
              <input
                type="file"
                accept=".pdf,.json,.xml,application/pdf,application/json,application/xml"
                onChange={(e) => setFile(e.target.files?.[0] || null)}
              />
            </Field>
            <Field label="Known publication time · ISO with timezone">
              <input
                value={published}
                onChange={(e) => setPublished(e.target.value)}
                required
              />
            </Field>
            <Field
              label="Source URL"
              help="Optional for uploads; required to configure a report link."
            >
              <input
                type="url"
                value={sourceUrl}
                onChange={(e) => setSourceUrl(e.target.value)}
                placeholder="https://company.example/investors/report.pdf"
              />
            </Field>
            <Field
              label="Expected reporting period end"
              help="Required for a configured report link."
            >
              <input
                type="date"
                value={periodEnd}
                onChange={(e) => setPeriodEnd(e.target.value)}
              />
            </Field>
            <Field label="SEC accession (if applicable)">
              <input
                value={accession}
                onChange={(e) => setAccession(e.target.value)}
                placeholder="0000000000-25-000001"
              />
            </Field>
            <Field label="Currency confirmed from the report">
              <select
                value={currencyHint}
                onChange={(e) => setCurrencyHint(e.target.value)}
              >
                <option value="">Read from document</option>
                <option value="USD">USD · caller confirmed</option>
                <option value="INR">INR · caller confirmed</option>
              </select>
            </Field>
          </div>
          <div className="panel-actions">
            <button
              className="button primary"
              disabled={props.demo || !!action.busy || !file || !props.entityId}
            >
              <FileUp size={15} /> Import selected file
            </button>
            <button
              className="button"
              type="button"
              disabled={
                props.demo || !!action.busy || !sourceUrl || !props.entityId
              }
              onClick={saveSource}
            >
              <Plus size={15} /> Add or update report link
            </button>
          </div>
        </form>
      </div>
      <div className="card">
        <h3>Discover reports from a reviewed feed</h3>
        <p className="muted">
          Use a permitted official RSS/Atom feed. Replacing this issuer’s feed
          does not remove saved facts.
        </p>
        <form onSubmit={configureFeed}>
          <div className="field-grid">
            <Field label="RSS or Atom feed URL">
              <input
                type="url"
                value={feedUrl}
                onChange={(e) => setFeedUrl(e.target.value)}
                placeholder="https://company.example/investors/feed.xml"
                required
              />
            </Field>
            <Field label="Timezone for dates without an offset">
              <input
                value={zone}
                onChange={(e) => setZone(e.target.value)}
                placeholder="Asia/Kolkata"
              />
            </Field>
          </div>
          <button
            className="button"
            disabled={props.demo || !!action.busy || !props.entityId}
          >
            <Plus size={15} /> Save discovery feed
          </button>
        </form>
      </div>
      {receipt && (
        <div className="card">
          <h3>Import and source-check receipt</h3>
          <p className="muted">
            {Array.isArray(receipt.updated_fact_ids)
              ? `${receipt.updated_fact_ids.length} fact IDs updated. `
              : ""}
            {Array.isArray(receipt.thesis_updates)
              ? `${receipt.thesis_updates.length} thesis updates. `
              : ""}
            Open the evidence to inspect accepted inputs, refusals and source
            warnings.
          </p>
          <Evidence value={receipt} />
          <button
            className="button quiet"
            onClick={() => {
              const blob = new Blob([JSON.stringify(receipt, null, 2)], {
                type: "application/json",
              });
              const url = URL.createObjectURL(blob);
              const link = document.createElement("a");
              link.href = url;
              link.download = "filing-receipt.json";
              link.click();
              URL.revokeObjectURL(url);
            }}
          >
            <ArrowDownToLine size={14} /> Download receipt
          </button>
        </div>
      )}
    </section>
  );
}
