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

export type ClassificationStatus =
  | "pending"
  | "awaiting_review"
  | "verified"
  | "ambiguous"
  | "unsupported";

export type ClassificationReviewStatus =
  | "not_required"
  | "pending_review"
  | "analyst_reviewed"
  | "rejected";

export type ClassificationSourceKind =
  | "external_filing"
  | "exchange_disclosure"
  | "analyst_reviewed"
  | "batch_import"
  | "legacy_company_record";

export type OnboardingState =
  | "classification_pending"
  | "classification_awaiting_review"
  | "template_assignment_pending"
  | "research_ready"
  | "unsupported_classification";

export type AssignmentStatus =
  | "assigned"
  | "exact_classification_match"
  | "unassigned"
  | "unresolved";

export interface CompanyClassificationRead {
  company_id: string;
  legal_name: string;
  common_name: string;
  sector: string | null;
  industry: string | null;
  classification_status: ClassificationStatus;
  review_status: ClassificationReviewStatus;
  classification_source: ClassificationSourceKind | null;
  effective_date: string | null;
  source_reference: string | null;
  source_provider_name?: string | null;
  source_licensing_status?: string | null;
  data_source_id: string | null;
  retrieval_id: string | null;
  raw_payload_id: string | null;
  normalized_record_id: string | null;
  retrieved_at: string | null;
  reviewed_by: string | null;
  review_notes: string | null;
  raw_reported_text?: string | null;
  source_classification_text?: string | null;
  applicable_template_id: string | null;
  applicable_template_name: string | null;
  assignment_status: AssignmentStatus;
  active_assignment_id: string | null;
  active_assignment_source: string | null;
  active_assignment_effective_date: string | null;
  onboarding_state: OnboardingState;
  blocking_reason: string | null;
}

export interface CompanyClassificationUpsertRequest {
  sector?: string | null;
  industry?: string | null;
  classification_source?: "external_filing" | "exchange_disclosure" | "analyst_reviewed";
  source_reference?: string | null;
  raw_reported_text?: string | null;
  effective_date?: string | null;
  require_review?: boolean;
  auto_assign_template?: boolean;
  assigned_by?: string;
  notes?: string | null;
}

export interface CompanyClassificationReviewRequest {
  decision: "approve" | "reject";
  sector?: string | null;
  industry?: string | null;
  effective_date?: string | null;
  reviewed_by?: string;
  review_notes?: string | null;
  source_reference?: string | null;
  assign_template?: boolean;
}

export interface SectorTemplateAssignRequest {
  template_id: string;
  assignment_reason: string;
  effective_date: string;
  assigned_by?: string;
  assignment_source?: "manual" | "exact_classification" | "system";
}

export interface ClassificationCoverageRead {
  total_companies: number;
  total_securities: number;
  classified_companies: number;
  pending_companies: number;
  verified_classifications: number;
  awaiting_review: number;
  unsupported_classifications: number;
  ambiguous_classifications: number;
  active_template_assignments: number;
  valid_template_assignments?: number;
  research_ready_companies: number;
}

export interface CompanyDataCoverageRead {
  financial_periods_count: number;
  latest_period_end: string | null;
  reporting_bases: string[];
  market_observations_count: number;
  latest_trading_date: string | null;
  ratio_results_count: number;
  growth_results_count: number;
  technical_indicators_count: number;
  valuation_runs_count: number;
  eligible_valuation_runs_count: number;
  risk_assessment_runs_count: number;
  framework_assessment_runs_count: number;
  research_report_runs_count: number;
}

export interface CompanyResearchProfileRead {
  classification: CompanyClassificationRead;
  data_coverage: CompanyDataCoverageRead;
  expected_report_outcome: "complete_eligible" | "partial_eligible" | "blocked";
  report_readiness_notes: string[];
}

export type ClassificationQueueFilter =
  | "needs_attention"
  | "pending"
  | "awaiting_review"
  | "ambiguous"
  | "unsupported"
  | "assignment_gap"
  | "all";

export interface ClassificationQueueSymbolRead {
  security_id: string;
  exchange: ExchangeCode;
  symbol: string;
  bse_security_code?: string | null;
  isin?: string | null;
}

export interface ClassificationQueueItemRead {
  company_id: string;
  legal_name: string;
  common_name: string;
  isin?: string | null;
  symbols: ClassificationQueueSymbolRead[];
  sector: string | null;
  industry: string | null;
  classification_status: ClassificationStatus;
  review_status: ClassificationReviewStatus;
  classification_source: ClassificationSourceKind | null;
  onboarding_state: OnboardingState;
  assignment_status: AssignmentStatus;
  applicable_template_id: string | null;
  active_assignment_id: string | null;
  active_assignment_count: number;
  has_assignment_gap: boolean;
  source_provider_name?: string | null;
  source_licensing_status?: string | null;
  source_reference?: string | null;
  raw_reported_text?: string | null;
  submitted_record?: Record<string, unknown> | null;
  reviewed_by?: string | null;
  review_notes?: string | null;
  effective_date?: string | null;
  blocking_reason?: string | null;
  attention_reasons: string[];
}

export interface ClassificationReviewQueueResponse {
  total: number;
  limit: number;
  offset: number;
  filter: ClassificationQueueFilter;
  items: ClassificationQueueItemRead[];
}
