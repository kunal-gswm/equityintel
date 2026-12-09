export type ExchangeCode = "NSE" | "BSE";
export type SecurityType =
  | "EQUITY"
  | "PREFERENCE"
  | "REIT"
  | "INVIT"
  | "ETF"
  | "OTHER";
export type ListingStatus = "ACTIVE" | "SUSPENDED" | "DELISTED";
export type ResolutionStatus = "exact" | "ambiguous" | "not_found";

export interface SecuritySearchMatch {
  security_id: string;
  company_id: string;
  company_common_name: string;
  company_legal_name: string;
  exchange: ExchangeCode;
  symbol: string;
  bse_security_code: string | null;
  isin: string;
  series: string;
  security_type: SecurityType;
  listing_status: ListingStatus;
  match_reason: string;
}

export interface SecuritySearchResponse {
  query: string;
  resolution_status: ResolutionStatus;
  matches: SecuritySearchMatch[];
}

export interface CompanyRead {
  id: string;
  legal_name: string;
  common_name: string;
  cin: string | null;
  sector: string | null;
  industry: string | null;
  website: string | null;
  created_at: string;
  updated_at: string;
}

export interface SecurityDetailRead {
  id: string;
  company_id: string;
  isin: string;
  exchange: ExchangeCode;
  symbol: string;
  bse_security_code: string | null;
  series: string;
  security_type: SecurityType;
  listing_status: ListingStatus;
  listing_date: string | null;
  delisting_date: string | null;
  currency: string;
  created_at: string;
  updated_at: string;
  company: CompanyRead;
}

export type ReportingBasis = "standalone" | "consolidated";
export type ClaimType =
  | "reported_fact"
  | "calculated_result"
  | "analyst_assumption"
  | "interpretation"
  | (string & {});
export type CoverageStatus =
  | "complete"
  | "partial"
  | "missing"
  | "blocked_by_quality";

export const SUPPORTED_SECTION_KEYS = [
  "cover",
  "executive_summary",
  "financial_analysis",
  "technical_analysis",
  "valuation",
  "investor_frameworks",
  "risk_register",
  "limitations_and_methodology",
] as const;

export type SupportedSectionKey = (typeof SUPPORTED_SECTION_KEYS)[number];

export interface ResearchReportGenerateRequest {
  as_of_date: string;
  security_id?: string | null;
  financial_period_id?: string | null;
  reporting_basis?: ReportingBasis | null;
  analyst_notes?: Partial<Record<SupportedSectionKey, string>>;
  created_by?: string;
}

export interface ReportClaim {
  claim_type: ClaimType;
  label?: string;
  statement: string;
  value?: unknown;
  unit?: string | null;
  period_or_date?: string | null;
  source_ref?: Record<string, unknown>;
}

export interface ResearchReportSectionRead {
  id: string;
  report_run_id: string;
  section_key: string;
  section_title: string;
  section_order: number;
  coverage_status: CoverageStatus;
  summary_text: string;
  structured_content_json: Record<string, unknown>;
  claims_json: ReportClaim[];
  missing_data_json: string[];
  limitations_json: string[];
  generated_at: string;
}

export interface ResearchReportSummaryRead {
  id: string;
  company_id: string;
  security_id: string | null;
  financial_period_id: string | null;
  template_assignment_id: string | null;
  template_id: string;
  template_revision: string;
  as_of_date: string;
  reporting_basis: string | null;
  report_catalogue_version: string;
  report_catalogue_revision: string;
  input_snapshot_json: Record<string, unknown>;
  data_coverage_json: Record<string, unknown>;
  missing_data_json: string[];
  limitations_json: string[];
  methodology_json: Record<string, unknown>;
  disclaimer: string;
  content_checksum: string;
  created_by: string;
  generated_at: string;
}

export interface ResearchReportDetailRead extends ResearchReportSummaryRead {
  sections: ResearchReportSectionRead[];
}
