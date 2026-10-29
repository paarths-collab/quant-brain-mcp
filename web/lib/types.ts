export interface FinancialFact {
  id: string;
  entity_id: string;
  metric: string;
  metric_definition?: string | null;
  value: string | null;
  missing_reason?: string | null;
  scale: string;
  kind: string;
  currency: string | null;
  period_start: string;
  period_end: string;
  period_type?: string;
  basis: string;
  source_id: string;
  source_locator: string;
  available_at: string | null;
  fiscal_year?: number | null;
  extraction_status?: string;
  raw_value?: string;
  raw_unit?: string;
}
export interface SourceSnapshot {
  id: string;
  provider?: string | null;
  url?: string | null;
  retrieved_at?: string;
  published_at?: string | null;
  content_hash?: string | null;
  rights_policy?: string | null;
  document_id?: string | null;
}
export interface FinancialRow {
  fact: FinancialFact;
  snapshot?: SourceSnapshot;
  normalized_value: string | null;
  source_fact_ids?: string[];
  derivation?: unknown;
}
export interface CompanyFinancials {
  entity_id?: string;
  as_of?: string;
  rows: FinancialRow[];
  warnings?: string[];
  total_rows?: number;
  rows_truncated?: boolean;
  comparisons?: {
    metric: string;
    period: string;
    calculation?: { value: string; output_unit?: string };
    unavailable?: { code: string; message: string };
  }[];
  ttm?: FinancialRow[];
}
export interface Issuer {
  entity_id: string;
  entity_name: string;
  market: string;
  tickers?: string[];
  stored_facts_ready?: boolean;
  ready?: boolean;
  stored_fact_count?: number;
}
export interface WorkspaceResult {
  configured: boolean;
  connected: boolean;
  companies: Issuer[];
  system?: Record<string, unknown>;
  error?: { code: string; message: string };
}
export interface CompanyResult {
  financials: CompanyFinancials;
  sourceStatus: Record<string, unknown>;
  theses: Record<string, unknown>[];
}
