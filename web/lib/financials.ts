import type { CompanyFinancials, FinancialRow } from "./types";
export type ReportingPeriod = "quarterly" | "annual";
export function periodOf(row: FinancialRow): string {
  if (row.fact.period_type === "instant") return "instant";
  const days =
    (Date.parse(row.fact.period_end) - Date.parse(row.fact.period_start)) /
      86400000 +
    1;
  return days >= 350
    ? "annual"
    : days >= 80 && days <= 100
      ? "quarterly"
      : "other";
}
export function rowsFor(
  data: CompanyFinancials | null,
  metric: string,
  period: ReportingPeriod,
): FinancialRow[] {
  return (data?.rows || [])
    .filter((r) => r.fact.metric === metric && periodOf(r) === period)
    .sort((a, b) => a.fact.period_end.localeCompare(b.fact.period_end));
}
export function latest(
  data: CompanyFinancials | null,
  metric: string,
  period: ReportingPeriod,
): FinancialRow | undefined {
  return rowsFor(data, metric, period).at(-1);
}
export function money(
  value: string | null | undefined,
  currency = "USD",
  kind = "monetary",
): string {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const number = Number(value),
    abs = Math.abs(number);
  if (["count", "ratio", "percent"].includes(kind))
    return `${number < 0 ? "−" : ""}${abs.toLocaleString("en-US", { maximumFractionDigits: 2 })}${kind === "percent" ? "%" : kind === "ratio" ? "×" : ""}`;
  const sign =
    currency === "INR" ? "₹" : currency === "USD" ? "$" : `${currency} `;
  if (kind === "per_share")
    return `${number < 0 ? "−" : ""}${sign}${abs.toLocaleString("en-US", { maximumFractionDigits: 2, minimumFractionDigits: 2 })}`;
  const units: [number, string][] =
    currency === "INR"
      ? [
          [1e7, "Cr"],
          [1e5, "L"],
        ]
      : [
          [1e9, "B"],
          [1e6, "M"],
          [1e3, "K"],
        ];
  const unit = units.find(([n]) => abs >= n);
  const shown = unit ? abs / unit[0] : abs;
  return `${number < 0 ? "−" : ""}${sign}${shown.toLocaleString("en-US", { maximumFractionDigits: shown >= 100 ? 1 : 2 })}${unit ? unit[1] : ""}`;
}
export function shortDate(value: string, year = true): string {
  const date = new Date(value);
  return Number.isFinite(date.valueOf())
    ? date.toLocaleDateString("en-GB", {
        day: "numeric",
        month: "short",
        timeZone: "UTC",
        ...(year ? { year: "numeric" as const } : {}),
      })
    : "Date unavailable";
}
export function monthLabel(value: string): string {
  return new Date(value).toLocaleDateString("en-GB", {
    month: "short",
    year: "2-digit",
    timeZone: "UTC",
  });
}
export const METRICS: Record<string, string> = {
  revenue: "Revenue",
  net_income: "Net income",
  operating_income: "Operating income",
  operating_cash_flow: "Operating cash flow",
  free_cash_flow: "Free cash flow",
  basic_eps: "Basic EPS",
  diluted_eps: "Diluted EPS",
  total_assets: "Total assets",
  total_liabilities: "Total liabilities",
  stockholders_equity: "Equity",
  total_debt: "Total debt",
  cash_and_equivalents: "Cash & equivalents",
};
export function metricLabel(metric: string): string {
  return METRICS[metric] || metric.replaceAll("_", " ");
}
export function percentChange(
  data: CompanyFinancials | null,
  metric: string,
): string | null {
  const comparison = data?.comparisons?.find(
    (c) => c.metric === metric && c.period === "yoy" && c.calculation,
  );
  if (!comparison?.calculation) return null;
  const n = Number(comparison.calculation.value);
  return Number.isFinite(n) ? `${n > 0 ? "+" : ""}${n.toFixed(1)}%` : null;
}
