import type { CompanyFinancials, FinancialRow, Issuer } from "./types";
export const DEMO_ISSUERS: Issuer[] = [
  {
    entity_id: "DEMO:ALPHA",
    entity_name: "Atlas Industries",
    market: "US",
    tickers: ["SYNTHETIC"],
    stored_fact_count: 50,
  },
  {
    entity_id: "DEMO:BETA",
    entity_name: "Northstar Manufacturing",
    market: "US",
    tickers: ["SYNTHETIC"],
    stored_fact_count: 50,
  },
];
export function demoFinancials(entity = "DEMO:ALPHA"): CompanyFinancials {
  const rows: FinancialRow[] = [];
  const offset = entity === "DEMO:BETA" ? 10 : 0;
  for (const year of [2024, 2025]) {
    const totals: Record<string, number> = {};
    for (let q = 1; q <= 4; q++) {
      const start = `${year}-${String(q * 3 - 2).padStart(2, "0")}-01`;
      const end = new Date(Date.UTC(year, q * 3, 0)).toISOString().slice(0, 10);
      const amounts = {
        revenue: 90 + 5 * q + (year === 2025 ? 10 : 0) - offset,
        net_income: 18 + q - (offset ? 2 : 0),
        operating_income: 25 + q,
        operating_cash_flow: 24 + q,
        free_cash_flow: 20 + q,
      };
      for (const [metric, value] of Object.entries(amounts)) {
        totals[metric] = (totals[metric] || 0) + value;
        rows.push(row(entity, metric, value, start, end, `${year}-Q${q}`));
      }
    }
    for (const [metric, value] of Object.entries(totals))
      rows.push(
        row(
          entity,
          metric,
          value,
          `${year}-01-01`,
          `${year}-12-31`,
          `${year}-annual`,
        ),
      );
  }
  return {
    entity_id: entity,
    as_of: "2026-06-01T00:00:00Z",
    rows,
    comparisons: [
      {
        metric: "revenue",
        period: "yoy",
        calculation: {
          value: entity === "DEMO:BETA" ? "10" : "9.090909090909090909",
          output_unit: "percent",
        },
      },
      {
        metric: "net_income",
        period: "yoy",
        calculation: { value: "0", output_unit: "percent" },
      },
    ],
    warnings: [
      "Invented demonstration data. No real issuer, disclosure or investment performance is represented.",
    ],
  };
}
function row(
  entity: string,
  metric: string,
  value: number,
  start: string,
  end: string,
  vintage: string,
): FinancialRow {
  const id = `synthetic-${entity}-${vintage}-${metric}`,
    source = `synthetic-${entity}-${vintage}`;
  return {
    fact: {
      id,
      entity_id: entity,
      metric,
      metric_definition: `synthetic ${metric}`,
      value: String(value),
      scale: "million",
      kind: "monetary",
      currency: "USD",
      period_start: start,
      period_end: end,
      period_type: "duration",
      basis: "consolidated",
      source_id: source,
      source_locator: "Invented demonstration statement; not a real disclosure",
      available_at: "2026-02-01T00:00:00Z",
      raw_value: String(value),
      raw_unit: "synthetic USD million",
      extraction_status: "unverified",
    },
    normalized_value: String(value * 1e6),
    source_fact_ids: [id],
    snapshot: {
      id: source,
      provider: "synthetic_example",
      retrieved_at: "2026-02-01T00:00:00Z",
      published_at: "2026-02-01T00:00:00Z",
      rights_policy: "Invented example; no official source document",
    },
  };
}
