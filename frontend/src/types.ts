export interface Company {
  id: number;
  name: string;
  ticker: string;
  exchange: string | null;
  industry: string | null;
  description: string | null;
  cik: string | null;
  created_at: string;
}

export interface Coverage {
  first_year: number | null;
  last_year: number | null;
  years_covered: number;
  missing_periods: number[];
  document_count: number;
  page_count: number;
}

export interface Counts {
  documents: number;
  metrics: number;
  events: number;
  relationships: number;
  statements: number;
  investigations: number;
}

export interface TrendPoint {
  fiscal_year: number;
  revenue: number;
  source_page: number | null;
  document_id: number | null;
  gross_margin: number | null;
  operating_margin: number | null;
  net_margin: number | null;
  free_cash_flow: number | null;
}

export interface EventRow {
  id: number;
  event_title: string;
  event_category: string;
  description: string | null;
  event_date: string | null;
  fiscal_year: number | null;
  source_document_id: number | null;
  source_page: number | null;
  source_section: string | null;
  evidence_text: string | null;
  related_metrics: string[];
  confidence: number;
  document_title?: string | null;
  relationships?: Relationship[];
}

export interface Relationship {
  id: number;
  source_event_id: number;
  target_event_id: number;
  relationship_type: string;
  explanation: string | null;
  confidence: number;
  source_title?: string;
  target_title?: string;
}

export interface InvestigationRow {
  id: number;
  company_id: number;
  company_ids?: string | null;
  title: string;
  research_question: string;
  status: "pending" | "running" | "completed" | "failed";
  context_tokens: number | null;
  output_tokens: number | null;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface EvidenceRow {
  id: number;
  investigation_id: number;
  claim_id: string;
  document_id: number | null;
  page_number: number | null;
  section_heading: string | null;
  supporting_text: string | null;
  claim_type: string;
  validation_status: string;
  validation_notes: string | null;
  document_title?: string | null;
}

export interface Claim {
  claim_id: string;
  text: string;
  claim_type: "FACT" | "CALCULATION" | "INFERENCE" | "CHECK";
  evidence_ids: string[];
  confidence: number | null;
  entity?: string | null;
  period?: string | null;
  metric?: string | null;
  value?: string | number | null;
  unit?: string | null;
  supporting_quote?: string | null;
}

export interface Contradiction {
  /** The deterministic API uses hashed string ids; numeric ids are also accepted. */
  id: number | string;
  contradiction_type: string;
  severity: string;
  claim_a: string;
  claim_b: string;
  evidence_a?: string | null;
  evidence_b?: string | null;
  explanation?: string | null;
  could_be_legitimate: boolean;
  source_document_id?: number | null;
  source_page?: number | null;
}

export interface ResearchResponse {
  research_question: string;
  executive_summary: string;
  key_findings: string[];
  historical_events: { title: string; category: string; date: string | null; description: string; evidence_ids: string[] }[];
  financial_analysis: string;
  management_analysis: string;
  risks: string[];
  contradictions: string[];
  claims: Claim[];
  limitations: string[];
  conclusion: string;
}

export interface ContextRun {
  id: number;
  model_name: string;
  input_tokens: number | null;
  output_tokens: number | null;
  token_source: "api" | "estimated";
  context_budget: number;
  document_count: number;
  reporting_periods: number[] | null;
  duration_ms: number | null;
  assembly_ms: number | null;
  response_ms: number | null;
  status: string;
  error: string | null;
  created_at: string;
  sources_meta: {
    sources: { evidence_id: string; kind: string; document_id: number | null; document_title: string | null; page_number: number | null; fiscal_year: number | null; estimated_tokens: number }[];
    excluded_documents: string[];
    estimated_context_tokens: number;
    context_utilization: number;
    evidence_summary: Record<string, unknown>;
    coverage_receipt?: {
      mode: string;
      pages_supplied: number;
      pages_total: number;
      documents_supplied: number;
      documents_excluded: string[];
      estimated_tokens: number;
      budget: number;
      exhaustive: boolean;
    };
  } | null;
}

export interface CalculationRow {
  id: number;
  metric_name: string;
  formula: string;
  input_values: string;
  calculated_value: number | null;
  unit: string | null;
  validation_status: string;
}

export interface InvestigationDetail {
  investigation: InvestigationRow;
  messages: { id: number; role: string; content: string; created_at: string }[];
  response: ResearchResponse | null;
  evidence: EvidenceRow[];
  calculations: CalculationRow[];
  context_run: ContextRun | null;
}

export interface DocumentRow {
  id: number;
  title: string;
  document_type: string;
  fiscal_year: number | null;
  fiscal_period: string | null;
  publication_date: string | null;
  source_url: string | null;
  page_count: number | null;
  accession_number: string | null;
  amendment: number;
  extraction_status: string;
  created_at: string;
}

export interface DocumentDetail extends DocumentRow {
  local_path: string | null;
  content_hash: string;
  pages: { page_number: number; section_heading: string | null; text_length: number }[];
}

export interface PageDetail {
  id: number;
  document_id: number;
  page_number: number;
  extracted_text: string;
  section_heading: string | null;
}

export interface SearchHit {
  id: number;
  document_id: number;
  page_number: number;
  section_heading: string | null;
  snippet: string;
  title: string;
  fiscal_year: number | null;
  document_type: string;
}

export interface Financials {
  series: Record<string, { fiscal_year: number; value: number; unit: string; source_page: number | null; document_id: number | null; reporting_basis: string }[]>;
  derived: { fiscal_year: number; gross_margin: number | null; operating_margin: number | null; net_margin: number | null; free_cash_flow: number | null; fcf_margin: number | null }[];
  revenue_cagr: number | null;
  period_range: [number, number] | null;
}

export interface OverviewData {
  company: Company;
  coverage: Coverage;
  counts: Counts;
  revenue_trend: TrendPoint[];
  important_events: EventRow[];
  recent_investigations: InvestigationRow[];
}

export interface SettingsData {
  model: string;
  api_base_url: string;
  api_key_configured: boolean;
  context_budget: number;
  company: string;
}

export interface ManagementStatement {
  id: number;
  statement_text: string;
  statement_category: string | null;
  publication_date: string | null;
  expected_period: string | null;
  source_page: number | null;
  source_section: string | null;
  outcome_status: string;
  fiscal_year: number | null;
  document_title: string;
}

export interface ScorecardStatusCounts {
  realized: number;
  partially: number;
  missed: number;
  reversed: number;
  not_evaluable: number;
  pending: number;
}

export interface ScorecardCategory {
  category: string;
  total: number;
  realized: number;
  partially: number;
  missed: number;
  reversed: number;
  not_evaluable: number;
  hit_rate: number | null;
  optimism_bias: number;
}

export interface CalibrationRow {
  fiscal_year: number;
  realized: number;
  missed: number;
  hit_rate: number;
}

export interface ManagementScorecard {
  company: string | null;
  total: number;
  evaluable: number;
  by_status: ScorecardStatusCounts;
  by_category: ScorecardCategory[];
  calibration: CalibrationRow[];
}

export interface RiskChangePair {
  from_year: number;
  to_year: number;
  added: string[];
  removed: string[];
  counts: { added: number; removed: number; unchanged: number };
}

export interface WhatChangedDocument {
  id: number;
  title: string;
  document_type: string;
  fiscal_year: number | null;
  publication_date: string | null;
}

export interface MetricChange {
  metric: string;
  latest_year: number;
  latest_value: number;
  previous_value: number | null;
  change_pct: number | null;
}

export interface WhatChanged {
  latest_document: WhatChangedDocument | null;
  previous_document: WhatChangedDocument | null;
  risk: { added: string[]; removed: string[] };
  metrics: MetricChange[];
}
