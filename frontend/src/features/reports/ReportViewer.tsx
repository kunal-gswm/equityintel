"use client";

import { useState } from "react";
import {
  claimBadgeClass,
  coverageBadgeClass,
  extractReportOwnSymbol,
  formatClaimLabel,
  formatDisplayValue,
  formatSourceRefEntries,
  resolveReportPdfFallbackFilename,
  sortSectionsInOrder,
} from "@/features/reports/formatters";
import { ApiClientError } from "@/lib/api/client";
import { fetchReportPdfBlob, triggerBrowserBlobDownload } from "@/lib/api/research";
import type {
  ReportClaim,
  ResearchReportDetailRead,
  ResearchReportSectionRead,
} from "@/types/research";

interface ReportViewerProps {
  report: ResearchReportDetailRead;
  selectedSecurityId?: string | null;
  selectedSecuritySymbol?: string;
}

function ProvenancePills({ sourceRef }: { sourceRef?: Record<string, unknown> }) {
  const entries = formatSourceRefEntries(sourceRef);
  if (entries.length === 0) {
    return <span className="muted-text">None</span>;
  }
  return (
    <div className="provenance-list">
      {entries.map(([key, value]) => (
        <span key={key} className="provenance-item mono">
          {key}={value}
        </span>
      ))}
    </div>
  );
}

function ClaimsBlock({ claims }: { claims: ReportClaim[] }) {
  if (claims.length === 0) {
    return <p className="muted-text">No persisted claims in this section.</p>;
  }
  return (
    <div className="claims-stack">
      <h4 className="sub-heading">Persisted Claims &amp; Traceability</h4>
      {claims.map((claim, index) => (
        <div key={`${claim.label ?? "claim"}-${index}`} className="claim-item">
          <div className="claim-header">
            <span className={claimBadgeClass(claim.claim_type)}>
              {formatClaimLabel(claim.claim_type)}
            </span>
            {claim.label && <span className="mono muted-text">{claim.label}</span>}
          </div>
          <p className="claim-statement">{claim.statement}</p>
          <div className="claim-meta">
            {claim.value !== undefined && claim.value !== null && (
              <span className="mono">Value: {formatDisplayValue(claim.value)}</span>
            )}
            {claim.unit && <span className="mono">Unit: {claim.unit}</span>}
            {claim.period_or_date && (
              <span className="mono">Period/Date: {claim.period_or_date}</span>
            )}
          </div>
          {claim.source_ref && Object.keys(claim.source_ref).length > 0 && (
            <ProvenancePills sourceRef={claim.source_ref} />
          )}
        </div>
      ))}
    </div>
  );
}

function asArrayOfRecords(val: unknown): Array<Record<string, unknown>> {
  return Array.isArray(val)
    ? val.filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null)
    : [];
}

function SectionStructuredContent({ section }: { section: ResearchReportSectionRead }) {
  const sc = section.structured_content_json;
  const key = section.section_key;

  if (key === "financial_analysis") {
    const facts = asArrayOfRecords(sc.reported_facts);
    const calcs = asArrayOfRecords(sc.calculated_results);
    return (
      <div className="panel-stack">
        {facts.length > 0 && (
          <div>
            <h4 className="sub-heading">Reported Facts (T09)</h4>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th>Value</th>
                    <th>Unit</th>
                    <th>Period</th>
                    <th>Provenance</th>
                  </tr>
                </thead>
                <tbody>
                  {facts.map((f, idx) => (
                    <tr key={`${String(f.metric_key)}-${idx}`}>
                      <td className="mono">
                        {formatDisplayValue(f.statement_type)}.{formatDisplayValue(f.metric_key)}
                      </td>
                      <td className="mono">{formatDisplayValue(f.value)}</td>
                      <td>{formatDisplayValue(f.unit)}</td>
                      <td className="mono">{formatDisplayValue(f.period_end)}</td>
                      <td>
                        <ProvenancePills
                          sourceRef={
                            typeof f.source_ref === "object" && f.source_ref !== null
                              ? (f.source_ref as Record<string, unknown>)
                              : undefined
                          }
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {calcs.length > 0 && (
          <div>
            <h4 className="sub-heading">Calculated Ratios &amp; Growth (T11 / T12)</h4>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th>Value</th>
                    <th>Unit</th>
                    <th>Status</th>
                    <th>Period</th>
                    <th>Reference</th>
                  </tr>
                </thead>
                <tbody>
                  {calcs.map((c, idx) => (
                    <tr key={`${String(c.id)}-${idx}`}>
                      <td className="mono">
                        {formatDisplayValue(c.kind)}.{formatDisplayValue(c.id)}
                      </td>
                      <td className="mono">{formatDisplayValue(c.value)}</td>
                      <td>{formatDisplayValue(c.unit)}</td>
                      <td>
                        <span className="status-label">{formatDisplayValue(c.status)}</span>
                      </td>
                      <td className="mono">{formatDisplayValue(c.period_end)}</td>
                      <td>
                        <ProvenancePills
                          sourceRef={
                            typeof c.source_ref === "object" && c.source_ref !== null
                              ? (c.source_ref as Record<string, unknown>)
                              : undefined
                          }
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    );
  }

  if (key === "technical_analysis") {
    const obs =
      typeof sc.latest_market_observation === "object" && sc.latest_market_observation !== null
        ? (sc.latest_market_observation as Record<string, unknown>)
        : null;
    const inds = asArrayOfRecords(sc.indicators);
    return (
      <div className="panel-stack">
        {obs && (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Trading Date</th>
                  <th>Close</th>
                  <th>Unit</th>
                  <th>Policy</th>
                  <th>Provenance</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td className="mono">{formatDisplayValue(obs.trading_date)}</td>
                  <td className="mono">{formatDisplayValue(obs.close)}</td>
                  <td>{formatDisplayValue(obs.unit)}</td>
                  <td className="mono">{formatDisplayValue(obs.adjustment_policy)}</td>
                  <td>
                    <ProvenancePills
                      sourceRef={
                        typeof obs.source_ref === "object" && obs.source_ref !== null
                          ? (obs.source_ref as Record<string, unknown>)
                          : undefined
                      }
                    />
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        )}
        {inds.length > 0 && (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Indicator</th>
                  <th>Value</th>
                  <th>Unit</th>
                  <th>Status</th>
                  <th>Date</th>
                </tr>
              </thead>
              <tbody>
                {inds.map((ind, idx) => (
                  <tr key={`${String(ind.indicator_id)}-${idx}`}>
                    <td className="mono">
                      {formatDisplayValue(ind.indicator_id)} (
                      {formatDisplayValue(ind.parameter_key)})
                    </td>
                    <td className="mono">{formatDisplayValue(ind.value)}</td>
                    <td>{formatDisplayValue(ind.unit)}</td>
                    <td>
                      <span className="status-label">{formatDisplayValue(ind.status)}</span>
                    </td>
                    <td className="mono">{formatDisplayValue(ind.trading_date)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    );
  }

  if (key === "valuation") {
    const vals = asArrayOfRecords(sc.valuations);
    if (vals.length === 0) {
      return null;
    }
    return (
      <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th>Method</th>
              <th>Suitability</th>
              <th>Status</th>
              <th>Intrinsic/Share</th>
              <th>Multiple</th>
              <th>Currency</th>
            </tr>
          </thead>
          <tbody>
            {vals.map((v, idx) => (
              <tr key={`${String(v.method_id)}-${idx}`}>
                <td className="mono">{formatDisplayValue(v.method_id)}</td>
                <td>{formatDisplayValue(v.suitability_tier)}</td>
                <td>
                  <span className="status-label">{formatDisplayValue(v.status)}</span>
                </td>
                <td className="mono">{formatDisplayValue(v.intrinsic_value_per_share)}</td>
                <td className="mono">{formatDisplayValue(v.multiple_value)}</td>
                <td className="mono">{formatDisplayValue(v.currency)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  if (key === "investor_frameworks") {
    const results = asArrayOfRecords(sc.results);
    if (results.length === 0) {
      return null;
    }
    return (
      <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th>Framework</th>
              <th>Criterion</th>
              <th>Status</th>
              <th>Explanation</th>
              <th>Period</th>
            </tr>
          </thead>
          <tbody>
            {results.map((r, idx) => (
              <tr key={`${String(r.criterion_id)}-${idx}`}>
                <td className="mono">{formatDisplayValue(r.framework_id)}</td>
                <td className="mono">{formatDisplayValue(r.criterion_id)}</td>
                <td>
                  <span className="status-label">{formatDisplayValue(r.status)}</span>
                </td>
                <td>{formatDisplayValue(r.explanation)}</td>
                <td className="mono">{formatDisplayValue(r.period_end)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  if (key === "risk_register") {
    const entries = asArrayOfRecords(sc.entries);
    if (entries.length === 0) {
      return null;
    }
    return (
      <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th>Rule ID</th>
              <th>Category</th>
              <th>Status</th>
              <th>Likelihood</th>
              <th>Impact</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((e, idx) => (
              <tr key={`${String(e.rule_id)}-${idx}`}>
                <td className="mono">{formatDisplayValue(e.rule_id)}</td>
                <td>{formatDisplayValue(e.risk_category)}</td>
                <td>
                  <span className="status-label">{formatDisplayValue(e.assessment_status)}</span>
                </td>
                <td>{formatDisplayValue(e.likelihood)}</td>
                <td>{formatDisplayValue(e.impact)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  return null;
}

export function ReportViewer({
  report,
  selectedSecurityId,
  selectedSecuritySymbol,
}: ReportViewerProps) {
  const [pdfDownloading, setPdfDownloading] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const orderedSections = sortSectionsInOrder(report.sections);
  const ownSymbol = extractReportOwnSymbol(report);
  const isSecurityMismatch =
    selectedSecurityId !== undefined &&
    selectedSecurityId !== null &&
    report.security_id !== null &&
    report.security_id !== selectedSecurityId;

  async function handleExportPdf() {
    if (pdfDownloading) {
      return;
    }
    setPdfError(null);
    setPdfDownloading(true);
    try {
      const fallbackName = resolveReportPdfFallbackFilename(
        report,
        selectedSecurityId,
        selectedSecuritySymbol,
      );
      const { blob, filename } = await fetchReportPdfBlob(report.id, fallbackName);
      triggerBrowserBlobDownload(blob, filename);
    } catch (err) {
      const msg =
        err instanceof ApiClientError
          ? err.detail
          : err instanceof Error
            ? err.message
            : "Failed to download PDF.";
      setPdfError(msg);
    } finally {
      setPdfDownloading(false);
    }
  }

  return (
    <div className="panel-stack">
      <div className="report-meta-bar">
        <div className="panel-stack-tight">
          <div className="meta-grid">
            <span>
              <strong>Report ID:</strong> <span className="mono">{report.id}</span>
            </span>
            <span>
              <strong>Report Security:</strong>{" "}
              {report.security_id === null ? (
                <span className="status-label">Company-wide (null)</span>
              ) : (
                <span className="mono">
                  {ownSymbol ? `${ownSymbol} (${report.security_id})` : report.security_id}
                </span>
              )}
            </span>
            <span>
              <strong>As-Of Date:</strong> <span className="mono">{report.as_of_date}</span>
            </span>
            <span>
              <strong>Template:</strong>{" "}
              <span className="mono">
                {report.template_id} ({report.template_revision})
              </span>
            </span>
            <span>
              <strong>Catalogue:</strong>{" "}
              <span className="mono">
                {report.report_catalogue_version} ({report.report_catalogue_revision})
              </span>
            </span>
            <span>
              <strong>Basis:</strong> {report.reporting_basis ?? "Unavailable"}
            </span>
            <span>
              <strong>Checksum:</strong>{" "}
              <span className="mono wrap-anywhere">{report.content_checksum}</span>
            </span>
          </div>
          <p className="muted-text">{report.disclaimer}</p>
        </div>

        <div className="pdf-action-col">
          <button
            type="button"
            className="btn-primary"
            disabled={pdfDownloading}
            onClick={() => void handleExportPdf()}
          >
            {pdfDownloading ? "Exporting PDF..." : "Download PDF"}
          </button>
          {pdfError && (
            <div className="alert-box alert-error" role="alert">
              {pdfError}
            </div>
          )}
        </div>
      </div>

      {isSecurityMismatch && (
        <div className="alert-box alert-warn" role="status">
          <span>
            <strong>Security Scope Notice:</strong> This persisted report is scoped to security{" "}
            <span className="mono">{report.security_id}</span>
            {ownSymbol ? ` (${ownSymbol})` : ""}, which differs from the currently selected
            listing (<span className="mono">{selectedSecurityId}</span>).
          </span>
        </div>
      )}

      {report.missing_data_json.length > 0 && (
        <div className="alert-box alert-warn">
          <strong>Missing Data:</strong>{" "}
          <span className="mono">{report.missing_data_json.join(", ")}</span>
        </div>
      )}

      <div className="sections-stack">
        {orderedSections.map((sec) => (
          <article key={sec.id} className="surface-inset section-article">
            <header className="section-article-header">
              <h3 className="sub-heading-lg">
                {sec.section_order}. {sec.section_title}
              </h3>
              <span className={coverageBadgeClass(sec.coverage_status)}>
                {sec.coverage_status}
              </span>
            </header>

            <p className="body-text">{sec.summary_text}</p>

            {sec.missing_data_json.length > 0 && (
              <p className="muted-text">
                <strong>Section Missing Data:</strong>{" "}
                <span className="mono">{sec.missing_data_json.join(", ")}</span>
              </p>
            )}

            <SectionStructuredContent section={sec} />
            <ClaimsBlock claims={sec.claims_json} />
          </article>
        ))}
      </div>
    </div>
  );
}
