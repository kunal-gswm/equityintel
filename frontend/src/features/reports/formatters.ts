import type {
  ClaimType,
  CoverageStatus,
  ResearchReportSectionRead,
  ResearchReportSummaryRead,
} from "@/types/research";

export function formatDisplayValue(value: unknown): string {
  if (value === null || value === undefined) {
    return "Unavailable";
  }
  if (typeof value === "string") {
    return value.trim() === "" ? "Unavailable" : value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value);
}

export function formatClaimLabel(claimType: ClaimType): string {
  switch (claimType) {
    case "reported_fact":
      return "Reported Fact";
    case "calculated_result":
      return "Calculated Result";
    case "analyst_assumption":
      return "Analyst Assumption";
    case "interpretation":
      return "Interpretation";
    default:
      return String(claimType || "Unclassified");
  }
}

export function claimBadgeClass(claimType: ClaimType): string {
  switch (claimType) {
    case "reported_fact":
      return "claim-badge claim-badge-fact";
    case "calculated_result":
      return "claim-badge claim-badge-calc";
    case "analyst_assumption":
      return "claim-badge claim-badge-assumption";
    case "interpretation":
      return "claim-badge claim-badge-interp";
    default:
      return "claim-badge claim-badge-neutral";
  }
}

export function coverageBadgeClass(status: CoverageStatus): string {
  switch (status) {
    case "complete":
      return "status-label status-label-ok";
    case "partial":
      return "status-label status-label-warn";
    case "blocked_by_quality":
    case "missing":
      return "status-label status-label-error";
  }
}

export function formatSourceRefEntries(
  ref?: Record<string, unknown>,
): Array<[string, string]> {
  if (!ref) {
    return [];
  }
  return Object.entries(ref)
    .filter(([, val]) => val !== null && val !== undefined && String(val).trim() !== "")
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([k, v]) => [k, typeof v === "string" ? v : JSON.stringify(v)]);
}

export function sortSectionsInOrder(
  sections: ResearchReportSectionRead[],
): ResearchReportSectionRead[] {
  return [...sections].sort((a, b) => a.section_order - b.section_order);
}

export function extractReportOwnSymbol(
  report: ResearchReportSummaryRead & {
    sections?: ResearchReportSectionRead[];
  },
): string | undefined {
  const cover = report.sections?.find((s) => s.section_key === "cover");
  const sec = cover?.structured_content_json?.security;
  if (typeof sec === "object" && sec !== null && "symbol" in sec) {
    const sym = (sec as { symbol?: unknown }).symbol;
    if (typeof sym === "string" && sym.trim() !== "") {
      return sym.trim();
    }
  }
  return undefined;
}

export function resolveReportPdfFallbackFilename(
  report: ResearchReportSummaryRead & {
    sections?: ResearchReportSectionRead[];
  },
  selectedSecurityId?: string | null,
  selectedSecuritySymbol?: string,
): string {
  const ownSymbol = extractReportOwnSymbol(report);
  const matchingSelectedSymbol =
    report.security_id !== null &&
    selectedSecurityId !== null &&
    selectedSecurityId !== undefined &&
    report.security_id === selectedSecurityId
      ? selectedSecuritySymbol
      : undefined;
  return buildDefaultPdfFilename(report, ownSymbol ?? matchingSelectedSymbol);
}

export function buildDefaultPdfFilename(
  report: ResearchReportSummaryRead,
  symbol?: string,
): string {
  const base = (symbol || report.company_id.slice(0, 8))
    .replace(/[^A-Za-z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return `${base || "report"}_${report.as_of_date}_${report.id.slice(0, 8)}.pdf`;
}
