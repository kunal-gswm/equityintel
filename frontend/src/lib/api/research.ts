import {
  API_BASE_URL,
  ApiClientError,
  apiRequestJson,
  extractApiErrorMessage,
  extractFilenameFromContentDisposition,
} from "@/lib/api/client";
import type {
  ClassificationCoverageRead,
  ClassificationQueueFilter,
  ClassificationReviewQueueResponse,
  CompanyClassificationRead,
  CompanyClassificationReviewRequest,
  CompanyClassificationUpsertRequest,
  CompanyResearchProfileRead,
  ResearchReportDetailRead,
  ResearchReportGenerateRequest,
  ResearchReportSummaryRead,
  SectorTemplateAssignRequest,
  SecurityDetailRead,
  SecuritySearchResponse,
} from "@/types/research";

export async function searchSecurities(
  query: string,
  signal?: AbortSignal,
): Promise<SecuritySearchResponse> {
  const trimmed = query.trim();
  const params = new URLSearchParams({ q: trimmed });
  return apiRequestJson<SecuritySearchResponse>(
    `/api/v1/securities/search?${params.toString()}`,
    { signal },
  );
}

export async function getSecurityDetail(
  securityId: string,
  signal?: AbortSignal,
): Promise<SecurityDetailRead> {
  return apiRequestJson<SecurityDetailRead>(
    `/api/v1/securities/${encodeURIComponent(securityId)}`,
    { signal },
  );
}

export async function generateResearchReport(
  companyId: string,
  payload: ResearchReportGenerateRequest,
): Promise<ResearchReportDetailRead> {
  return apiRequestJson<ResearchReportDetailRead>(
    `/api/v1/reports/companies/${encodeURIComponent(companyId)}/generate`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export async function listReportHistory(
  companyId: string,
  signal?: AbortSignal,
): Promise<ResearchReportSummaryRead[]> {
  return apiRequestJson<ResearchReportSummaryRead[]>(
    `/api/v1/reports/companies/${encodeURIComponent(companyId)}/history`,
    { signal },
  );
}

export async function getReportDetail(
  reportId: string,
  signal?: AbortSignal,
): Promise<ResearchReportDetailRead> {
  return apiRequestJson<ResearchReportDetailRead>(
    `/api/v1/reports/${encodeURIComponent(reportId)}`,
    { signal },
  );
}

export async function getCompanyClassification(
  companyId: string,
  signal?: AbortSignal,
): Promise<CompanyClassificationRead> {
  return apiRequestJson<CompanyClassificationRead>(
    `/api/v1/securities/companies/${encodeURIComponent(companyId)}/classification`,
    { signal },
  );
}

export async function getCompanyResearchProfile(
  companyId: string,
  securityId?: string | null,
  signal?: AbortSignal,
): Promise<CompanyResearchProfileRead> {
  const params = new URLSearchParams();
  if (securityId) {
    params.set("security_id", securityId);
  }
  const qs = params.toString();
  return apiRequestJson<CompanyResearchProfileRead>(
    `/api/v1/securities/companies/${encodeURIComponent(companyId)}/research-profile${qs ? `?${qs}` : ""}`,
    { signal },
  );
}

export async function getClassificationCoverage(
  signal?: AbortSignal,
): Promise<ClassificationCoverageRead> {
  return apiRequestJson<ClassificationCoverageRead>(
    "/api/v1/securities/classification-coverage",
    { signal },
  );
}

export interface ClassificationReviewQueueParams {
  q?: string;
  filter?: ClassificationQueueFilter;
  limit?: number;
  offset?: number;
}

export async function getClassificationReviewQueue(
  params: ClassificationReviewQueueParams = {},
  signal?: AbortSignal,
): Promise<ClassificationReviewQueueResponse> {
  const sp = new URLSearchParams();
  if (params.q && params.q.trim()) {
    sp.set("q", params.q.trim());
  }
  if (params.filter) {
    sp.set("filter", params.filter);
  }
  if (params.limit !== undefined) {
    sp.set("limit", String(params.limit));
  }
  if (params.offset !== undefined) {
    sp.set("offset", String(params.offset));
  }
  const qs = sp.toString();
  return apiRequestJson<ClassificationReviewQueueResponse>(
    `/api/v1/securities/classification-review-queue${qs ? `?${qs}` : ""}`,
    { signal },
  );
}

export async function upsertCompanyClassification(
  companyId: string,
  payload: CompanyClassificationUpsertRequest,
): Promise<CompanyClassificationRead> {
  return apiRequestJson<CompanyClassificationRead>(
    `/api/v1/securities/companies/${encodeURIComponent(companyId)}/classification`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export async function reviewCompanyClassification(
  companyId: string,
  payload: CompanyClassificationReviewRequest,
): Promise<CompanyClassificationRead> {
  return apiRequestJson<CompanyClassificationRead>(
    `/api/v1/securities/companies/${encodeURIComponent(companyId)}/classification/review`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export async function assignSectorTemplate(
  companyId: string,
  payload: SectorTemplateAssignRequest,
): Promise<unknown> {
  return apiRequestJson<unknown>(
    `/api/v1/sector-templates/companies/${encodeURIComponent(companyId)}/assign`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export interface PdfDownloadResult {
  blob: Blob;
  filename: string;
}

export async function fetchReportPdfBlob(
  reportId: string,
  fallbackFilename: string,
): Promise<PdfDownloadResult> {
  const url = `${API_BASE_URL}/api/v1/reports/${encodeURIComponent(reportId)}/pdf`;
  let response: Response;
  try {
    response = await fetch(url, { cache: "no-store" });
  } catch (err) {
    const message =
      err instanceof Error ? err.message : "Network error downloading PDF";
    throw new ApiClientError(0, message);
  }

  if (!response.ok) {
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    throw new ApiClientError(
      response.status,
      extractApiErrorMessage(payload, response.status),
    );
  }

  const blob = await response.blob();
  const filename = extractFilenameFromContentDisposition(
    response.headers.get("content-disposition"),
    fallbackFilename,
  );
  return { blob, filename };
}

export function triggerBrowserBlobDownload(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob);
  try {
    const anchor = document.createElement("a");
    anchor.href = objectUrl;
    anchor.download = filename;
    anchor.style.display = "none";
    document.body.appendChild(anchor);
    anchor.click();
    document.body.removeChild(anchor);
  } finally {
    URL.revokeObjectURL(objectUrl);
  }
}
