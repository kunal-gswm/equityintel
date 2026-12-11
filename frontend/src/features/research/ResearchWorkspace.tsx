"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ReportHistoryList } from "@/features/reports/ReportHistoryList";
import { ReportViewer } from "@/features/reports/ReportViewer";
import { ClassificationCoverageBar } from "@/features/research/ClassificationCoverageBar";
import { ClassificationReviewQueue } from "@/features/research/ClassificationReviewQueue";
import { CompanyOnboardingPanel } from "@/features/research/CompanyOnboardingPanel";
import { ReportGenerationForm } from "@/features/research/ReportGenerationForm";
import { SecuritySearchPanel } from "@/features/research/SecuritySearchPanel";
import { createReportCoordinator } from "@/features/research/selectionCoordinator";
import { ApiClientError } from "@/lib/api/client";
import {
  getCompanyResearchProfile,
  getReportDetail,
  getSecurityDetail,
  listReportHistory,
} from "@/lib/api/research";
import type {
  CompanyClassificationRead,
  CompanyDataCoverageRead,
  ResearchReportDetailRead,
  ResearchReportSummaryRead,
  SecurityDetailRead,
  SecuritySearchMatch,
} from "@/types/research";

type HistoryState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ok"; items: ResearchReportSummaryRead[] }
  | { kind: "error"; message: string };

type ReportDetailState =
  | { kind: "idle" }
  | { kind: "loading"; reportId: string }
  | { kind: "ok"; report: ResearchReportDetailRead }
  | { kind: "error"; message: string };

export function ResearchWorkspace() {
  const [selectedMatch, setSelectedMatch] = useState<SecuritySearchMatch | null>(null);
  const [workspaceView, setWorkspaceView] = useState<"research" | "review_queue">("research");
  const [securityDetail, setSecurityDetail] = useState<SecurityDetailRead | null>(null);
  const [classification, setClassification] = useState<CompanyClassificationRead | null>(null);
  const [dataCoverage, setDataCoverage] = useState<CompanyDataCoverageRead | null>(null);
  const [expectedOutcome, setExpectedOutcome] = useState<
    "complete_eligible" | "partial_eligible" | "blocked" | null
  >(null);
  const [readinessNotes, setReadinessNotes] = useState<string[]>([]);
  const [classificationLoading, setClassificationLoading] = useState(false);
  const [classificationError, setClassificationError] = useState<string | null>(null);
  const [coverageRefreshKey, setCoverageRefreshKey] = useState(0);
  const [historyState, setHistoryState] = useState<HistoryState>({ kind: "idle" });
  const [reportState, setReportState] = useState<ReportDetailState>({ kind: "idle" });

  const coordinatorRef = useRef(createReportCoordinator());

  const loadCompanyHistory = useCallback(
    async (companyId: string, seq: number, signal?: AbortSignal) => {
      const coord = coordinatorRef.current;
      setHistoryState({ kind: "loading" });
      try {
        const items = await listReportHistory(companyId, signal);
        if (seq !== coord.getSelectionSeq()) {
          return;
        }
        setHistoryState({ kind: "ok", items });
        if (items.length > 0) {
          const latestId = items[0].id;
          const { selectionSeq: selSeq, reportSeq: rSeq } = coord.beginLatestReport();
          setReportState({ kind: "loading", reportId: latestId });
          try {
            const detail = await getReportDetail(latestId, signal);
            if (coord.isReportRequestCurrent(selSeq, rSeq)) {
              setReportState({ kind: "ok", report: detail });
            }
          } catch (err) {
            if (err instanceof DOMException && err.name === "AbortError") {
              return;
            }
            if (coord.isReportRequestCurrent(selSeq, rSeq)) {
              setReportState({
                kind: "error",
                message:
                  err instanceof ApiClientError ? err.detail : "Failed to load latest report.",
              });
            }
          }
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        if (seq === coord.getSelectionSeq()) {
          setHistoryState({
            kind: "error",
            message:
              err instanceof ApiClientError ? err.detail : "Failed to load report history.",
          });
        }
      }
    },
    [],
  );

  function handleSelectSecurity(match: SecuritySearchMatch) {
    const changed = coordinatorRef.current.selectSecurity(
      selectedMatch?.security_id ?? null,
      match.security_id,
    );
    if (!changed) {
      return;
    }
    setSecurityDetail(null);
    setClassification(null);
    setDataCoverage(null);
    setExpectedOutcome(null);
    setReadinessNotes([]);
    setClassificationError(null);
    setReportState({ kind: "idle" });
    setSelectedMatch(match);
  }

  useEffect(() => {
    if (!selectedMatch) {
      return;
    }
    const coord = coordinatorRef.current;
    const seq = coord.getSelectionSeq();
    const controller = new AbortController();

    void (async () => {
      try {
        const detail = await getSecurityDetail(selectedMatch.security_id, controller.signal);
        if (seq === coord.getSelectionSeq()) {
          setSecurityDetail(detail);
        }
      } catch {
        // Keep search match summary if detail lookup fails or aborts.
      }
    })();

    setClassificationLoading(true);
    setClassificationError(null);
    void (async () => {
      try {
        const profile = await getCompanyResearchProfile(
          selectedMatch.company_id,
          selectedMatch.security_id,
          controller.signal,
        );
        if (seq === coord.getSelectionSeq()) {
          setClassification(profile.classification);
          setDataCoverage(profile.data_coverage);
          setExpectedOutcome(profile.expected_report_outcome);
          setReadinessNotes(profile.report_readiness_notes);
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        if (seq === coord.getSelectionSeq()) {
          setClassificationError(
            err instanceof ApiClientError
              ? err.detail
              : "Failed to load company classification status.",
          );
        }
      } finally {
        if (seq === coord.getSelectionSeq()) {
          setClassificationLoading(false);
        }
      }
    })();

    void loadCompanyHistory(selectedMatch.company_id, seq, controller.signal);
    return () => controller.abort();
  }, [selectedMatch, loadCompanyHistory]);

  async function handleSelectHistoricalReport(reportId: string) {
    await coordinatorRef.current.openHistoricalReport(reportId, getReportDetail, {
      onLoading: (id) => setReportState({ kind: "loading", reportId: id }),
      onSuccess: (detail) => setReportState({ kind: "ok", report: detail }),
      onError: (err) =>
        setReportState({
          kind: "error",
          message:
            err instanceof ApiClientError ? err.detail : "Failed to load historical report.",
        }),
    });
  }

  function handleReportGenerated(report: ResearchReportDetailRead) {
    coordinatorRef.current.markManualReportDisplayed();
    setReportState({ kind: "ok", report });
    if (selectedMatch && report.company_id === selectedMatch.company_id) {
      setHistoryState((prev) => {
        const { sections: _ignored, ...summary } = report;
        void _ignored;
        const existing = prev.kind === "ok" ? prev.items.filter((i) => i.id !== report.id) : [];
        return { kind: "ok", items: [summary, ...existing] };
      });
    }
  }

  return (
    <>
      <section className="surface-card" aria-labelledby="workspace-overview-heading">
        <h2 id="workspace-overview-heading" className="section-heading">
          Research Workspace
        </h2>
        <p className="body-text">
          Search NSE/BSE securities, generate deterministic non-AI research reports, inspect
          persisted sections and claim provenance, browse company report history, and export
          PDFs.
        </p>
        <div className="spacer-md" />
        <ClassificationCoverageBar refreshKey={coverageRefreshKey} />
        <div className="spacer-md" />
        <div className="form-actions">
          <button
            type="button"
            className={workspaceView === "research" ? "btn-primary" : "btn-secondary"}
            onClick={() => setWorkspaceView("research")}
          >
            Security Research &amp; Reports
          </button>
          <button
            type="button"
            className={workspaceView === "review_queue" ? "btn-primary" : "btn-secondary"}
            onClick={() => setWorkspaceView("review_queue")}
          >
            Classification Review Queue
          </button>
        </div>
        <div className="spacer-md" />
        {workspaceView === "research" && (
          <SecuritySearchPanel
            selectedSecurityId={selectedMatch?.security_id ?? null}
            onSelectSecurity={handleSelectSecurity}
          />
        )}
      </section>

      {workspaceView === "review_queue" && (
        <ClassificationReviewQueue
          onQueueUpdated={() => setCoverageRefreshKey((k) => k + 1)}
          onOpenSecurityInResearch={(match) => {
            setWorkspaceView("research");
            handleSelectSecurity(match);
          }}
        />
      )}

      {workspaceView === "research" && selectedMatch && (
        <section className="surface-card" aria-labelledby="selected-issuer-heading">
          <h2 id="selected-issuer-heading" className="section-heading">
            Selected Security &amp; Report Generation
          </h2>
          <div className="surface-inset selected-summary-box">
            <div className="meta-grid">
              <span>
                <strong>Company:</strong>{" "}
                {securityDetail?.company.legal_name ?? selectedMatch.company_legal_name}
              </span>
              <span>
                <strong>Listing:</strong>{" "}
                <span className="mono">
                  {selectedMatch.exchange}:{selectedMatch.symbol}
                </span>
              </span>
              <span>
                <strong>ISIN:</strong> <span className="mono">{selectedMatch.isin}</span>
              </span>
              <span>
                <strong>Sector:</strong>{" "}
                {securityDetail?.company.sector ?? "Pending detail"}
              </span>
            </div>
          </div>
          <div className="spacer-md" />
          <CompanyOnboardingPanel
            classification={classification}
            dataCoverage={dataCoverage}
            expectedOutcome={expectedOutcome}
            readinessNotes={readinessNotes}
            loading={classificationLoading}
            errorMessage={classificationError}
            onClassificationUpdated={(next) => {
              setClassification(next);
              setCoverageRefreshKey((k) => k + 1);
              if (selectedMatch) {
                void getCompanyResearchProfile(
                  selectedMatch.company_id,
                  selectedMatch.security_id,
                )
                  .then((profile) => {
                    setClassification(profile.classification);
                    setDataCoverage(profile.data_coverage);
                    setExpectedOutcome(profile.expected_report_outcome);
                    setReadinessNotes(profile.report_readiness_notes);
                  })
                  .catch(() => {
                    // Keep updated classification state if profile refresh fails
                  });
              }
            }}
          />
          <div className="spacer-md" />
          {classification?.onboarding_state === "research_ready" && (
            <ReportGenerationForm
              companyId={selectedMatch.company_id}
              securityId={selectedMatch.security_id}
              onReportGenerated={handleReportGenerated}
            />
          )}
        </section>
      )}

      {selectedMatch && (
        <section className="surface-card" aria-labelledby="report-history-heading">
          <h2 id="report-history-heading" className="section-heading">
            Research Report History
          </h2>
          <ReportHistoryList
            status={historyState.kind === "idle" ? "loading" : historyState.kind}
            reports={historyState.kind === "ok" ? historyState.items : []}
            selectedReportId={
              reportState.kind === "ok"
                ? reportState.report.id
                : reportState.kind === "loading"
                  ? reportState.reportId
                  : null
            }
            selectedSecurityId={selectedMatch.security_id}
            errorMessage={historyState.kind === "error" ? historyState.message : undefined}
            onSelectReport={(id) => void handleSelectHistoricalReport(id)}
            onRetry={() =>
              void loadCompanyHistory(
                selectedMatch.company_id,
                coordinatorRef.current.getSelectionSeq(),
              )
            }
          />
        </section>
      )}

      {reportState.kind === "loading" && (
        <section className="surface-card" aria-label="Loading report">
          <p className="muted-text" role="status">
            Loading report {reportState.reportId.slice(0, 8)}...
          </p>
        </section>
      )}

      {reportState.kind === "error" && (
        <section className="surface-card" aria-label="Report error">
          <div className="alert-box alert-error" role="alert">
            {reportState.message}
          </div>
        </section>
      )}

      {reportState.kind === "ok" && (
        <section className="surface-card" aria-labelledby="report-viewer-heading">
          <h2 id="report-viewer-heading" className="section-heading">
            Structured Research Report
          </h2>
          <ReportViewer
            report={reportState.report}
            selectedSecurityId={selectedMatch?.security_id ?? null}
            selectedSecuritySymbol={selectedMatch?.symbol}
          />
        </section>
      )}
    </>
  );
}
