import type { ResearchReportDetailRead } from "@/types/research";

export interface ReportCoordinator {
  getSelectionSeq: () => number;
  getReportSeq: () => number;
  selectSecurity: (
    currentSecurityId: string | null,
    nextSecurityId: string,
  ) => boolean;
  beginLatestReport: () => { selectionSeq: number; reportSeq: number };
  isReportRequestCurrent: (selectionSeq: number, reportSeq: number) => boolean;
  openHistoricalReport: (
    reportId: string,
    fetchDetail: (
      id: string,
      signal: AbortSignal,
    ) => Promise<ResearchReportDetailRead>,
    callbacks: {
      onLoading: (id: string) => void;
      onSuccess: (report: ResearchReportDetailRead) => void;
      onError: (err: unknown) => void;
    },
  ) => Promise<void>;
  markManualReportDisplayed: () => void;
  abortPendingDetail: () => void;
}

export function createReportCoordinator(): ReportCoordinator {
  let selectionSeq = 0;
  let reportSeq = 0;
  let detailAbort: AbortController | null = null;

  function abortPendingDetail() {
    detailAbort?.abort();
    detailAbort = null;
  }

  return {
    getSelectionSeq: () => selectionSeq,
    getReportSeq: () => reportSeq,
    selectSecurity(currentSecurityId, nextSecurityId) {
      if (currentSecurityId === nextSecurityId) {
        return false;
      }
      selectionSeq += 1;
      reportSeq += 1;
      abortPendingDetail();
      return true;
    },
    beginLatestReport() {
      reportSeq += 1;
      return { selectionSeq, reportSeq };
    },
    isReportRequestCurrent(selSeq, rSeq) {
      return selSeq === selectionSeq && rSeq === reportSeq;
    },
    async openHistoricalReport(reportId, fetchDetail, callbacks) {
      const selSeq = selectionSeq;
      const rSeq = ++reportSeq;
      abortPendingDetail();
      const controller = new AbortController();
      detailAbort = controller;
      callbacks.onLoading(reportId);
      try {
        const detail = await fetchDetail(reportId, controller.signal);
        if (selSeq === selectionSeq && rSeq === reportSeq) {
          callbacks.onSuccess(detail);
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        if (selSeq === selectionSeq && rSeq === reportSeq) {
          callbacks.onError(err);
        }
      } finally {
        if (detailAbort === controller) {
          detailAbort = null;
        }
      }
    },
    markManualReportDisplayed() {
      reportSeq += 1;
      abortPendingDetail();
    },
    abortPendingDetail,
  };
}
