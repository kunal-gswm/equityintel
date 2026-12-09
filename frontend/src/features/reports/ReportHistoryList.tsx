"use client";

import type { ResearchReportSummaryRead } from "@/types/research";

interface ReportHistoryListProps {
  status: "loading" | "ok" | "error";
  reports: ResearchReportSummaryRead[];
  selectedReportId: string | null;
  selectedSecurityId?: string | null;
  errorMessage?: string;
  onSelectReport: (reportId: string) => void;
  onRetry?: () => void;
}

export function ReportHistoryList({
  status,
  reports,
  selectedReportId,
  selectedSecurityId,
  errorMessage,
  onSelectReport,
  onRetry,
}: ReportHistoryListProps) {
  if (status === "loading") {
    return (
      <p className="muted-text" role="status">
        Loading persisted report history...
      </p>
    );
  }

  if (status === "error") {
    return (
      <div className="alert-box alert-error" role="alert">
        <span>{errorMessage ?? "Unable to load report history."}</span>
        {onRetry && (
          <button type="button" className="btn-secondary" onClick={onRetry}>
            Retry
          </button>
        )}
      </div>
    );
  }

  if (reports.length === 0) {
    return (
      <p className="muted-text">
        No persisted research reports found for this company yet.
      </p>
    );
  }

  return (
    <div className="table-scroll">
      <table className="data-table">
        <thead>
          <tr>
            <th>As-Of Date</th>
            <th>Report ID</th>
            <th>Security</th>
            <th>Template</th>
            <th>Basis</th>
            <th>Missing Data</th>
            <th>Generated At</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {reports.map((rep) => {
            const isSelected = rep.id === selectedReportId;
            const matchesSelectedSecurity =
              selectedSecurityId !== undefined &&
              selectedSecurityId !== null &&
              rep.security_id === selectedSecurityId;
            return (
              <tr
                key={rep.id}
                className={isSelected ? "row-selected" : undefined}
              >
                <td className="mono">{rep.as_of_date}</td>
                <td className="mono">{rep.id.slice(0, 8)}</td>
                <td>
                  {rep.security_id === null ? (
                    <span className="status-label">Company-wide</span>
                  ) : (
                    <span
                      className={
                        matchesSelectedSecurity
                          ? "status-label status-label-ok mono"
                          : "status-label mono"
                      }
                      title={rep.security_id}
                    >
                      {rep.security_id.slice(0, 8)}
                      {matchesSelectedSecurity ? " (selected)" : ""}
                    </span>
                  )}
                </td>
                <td className="mono">
                  {rep.template_id} ({rep.template_revision})
                </td>
                <td>{rep.reporting_basis ?? "Unavailable"}</td>
                <td>
                  {rep.missing_data_json.length === 0 ? (
                    <span className="status-label status-label-ok">None</span>
                  ) : (
                    <span className="status-label status-label-warn">
                      {rep.missing_data_json.length} item(s)
                    </span>
                  )}
                </td>
                <td className="mono">{rep.generated_at.slice(0, 19).replace("T", " ")}</td>
                <td>
                  <button
                    type="button"
                    className={isSelected ? "btn-secondary" : "btn-primary"}
                    onClick={() => onSelectReport(rep.id)}
                  >
                    {isSelected ? "Viewing" : "Open"}
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
