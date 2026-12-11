"use client";

import { useEffect, useState, type FormEvent } from "react";
import { ApiClientError } from "@/lib/api/client";
import {
  assignSectorTemplate,
  getCompanyClassification,
  reviewCompanyClassification,
  upsertCompanyClassification,
} from "@/lib/api/research";
import type {
  CompanyClassificationRead,
  CompanyDataCoverageRead,
  OnboardingState,
} from "@/types/research";

interface CompanyOnboardingPanelProps {
  classification: CompanyClassificationRead | null;
  dataCoverage?: CompanyDataCoverageRead | null;
  expectedOutcome?: "complete_eligible" | "partial_eligible" | "blocked" | null;
  readinessNotes?: string[];
  loading: boolean;
  errorMessage: string | null;
  onClassificationUpdated: (next: CompanyClassificationRead) => void;
}

const ONBOARDING_LABELS: Record<OnboardingState, { label: string; cls: string }> = {
  classification_pending: { label: "Classification pending", cls: "status-label status-label-warn" },
  classification_awaiting_review: {
    label: "Classification available, awaiting review",
    cls: "status-label status-label-warn",
  },
  template_assignment_pending: {
    label: "Template assignment pending",
    cls: "status-label status-label-warn",
  },
  research_ready: { label: "Research ready", cls: "status-label status-label-ok" },
  unsupported_classification: {
    label: "Unsupported classification",
    cls: "status-label status-label-error",
  },
};

export function CompanyOnboardingPanel({
  classification,
  dataCoverage,
  expectedOutcome,
  readinessNotes = [],
  loading,
  errorMessage,
  onClassificationUpdated,
}: CompanyOnboardingPanelProps) {
  const [sectorInput, setSectorInput] = useState("");
  const [industryInput, setIndustryInput] = useState("");
  const [notesInput, setNotesInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    setSectorInput(classification?.sector ?? "");
    setIndustryInput(classification?.industry ?? "");
    setNotesInput("");
    setActionError(null);
  }, [classification?.company_id, classification?.sector, classification?.industry]);

  if (loading) {
    return (
      <p className="muted-text" role="status">
        Loading company classification and sector-template onboarding status...
      </p>
    );
  }

  if (errorMessage) {
    return (
      <div className="alert-box alert-error" role="alert">
        {errorMessage}
      </div>
    );
  }

  if (!classification) {
    return null;
  }

  const badge = ONBOARDING_LABELS[classification.onboarding_state];

  async function handleSaveClassification(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!classification || submitting) {
      return;
    }
    if (!sectorInput.trim() && !industryInput.trim()) {
      setActionError("Provide at least a sector or an industry.");
      return;
    }
    setActionError(null);
    setSubmitting(true);
    try {
      const updated = await upsertCompanyClassification(classification.company_id, {
        sector: sectorInput.trim() || null,
        industry: industryInput.trim() || null,
        classification_source: "analyst_reviewed",
        auto_assign_template: true,
        notes: notesInput.trim() || "Analyst-reviewed onboarding classification",
      });
      onClassificationUpdated(updated);
    } catch (err) {
      setActionError(
        err instanceof ApiClientError
          ? err.detail
          : err instanceof Error
            ? err.message
            : "Failed to save classification.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleReview(decision: "approve" | "reject") {
    if (!classification || submitting) {
      return;
    }
    setActionError(null);
    setSubmitting(true);
    try {
      const updated = await reviewCompanyClassification(classification.company_id, {
        decision,
        assign_template: decision === "approve",
        review_notes: notesInput.trim() || undefined,
      });
      onClassificationUpdated(updated);
    } catch (err) {
      setActionError(
        err instanceof ApiClientError ? err.detail : "Failed to submit classification review.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleAssignTemplate() {
    if (!classification || !classification.applicable_template_id || submitting) {
      return;
    }
    setActionError(null);
    setSubmitting(true);
    try {
      await assignSectorTemplate(classification.company_id, {
        template_id: classification.applicable_template_id,
        assignment_reason: "Onboarded from verified company classification",
        effective_date: new Date().toISOString().slice(0, 10),
        assignment_source: "manual",
      });
      const refreshed = await getCompanyClassification(classification.company_id);
      onClassificationUpdated(refreshed);
    } catch (err) {
      setActionError(
        err instanceof ApiClientError ? err.detail : "Failed to assign sector template.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="panel-stack">
      <div className="surface-inset selected-summary-box">
        <div className="meta-grid">
          <span>
            <strong>Sector:</strong> {classification.sector ?? "Unavailable"}
          </span>
          <span>
            <strong>Industry:</strong> {classification.industry ?? "Unavailable"}
          </span>
          <span>
            <strong>Classification Status:</strong>{" "}
            <span className="mono">{classification.classification_status}</span>
          </span>
          <span>
            <strong>Applicable Template:</strong>{" "}
            <span className="mono">
              {classification.applicable_template_id ?? "Unassigned"}
            </span>
          </span>
          <span>
            <strong>Template Assignment:</strong>{" "}
            <span className="mono">{classification.assignment_status}</span>
          </span>
          <span>
            <strong>Onboarding State:</strong>{" "}
            <span className={badge.cls}>{badge.label}</span>
          </span>
        </div>
      </div>

      {dataCoverage && (
        <div className="surface-inset selected-summary-box" aria-label="Company data coverage">
          <div className="meta-grid">
            <span>
              <strong>Financial Periods:</strong>{" "}
              <span className="mono">
                {dataCoverage.financial_periods_count}
                {dataCoverage.latest_period_end ? ` (latest ${dataCoverage.latest_period_end})` : ""}
              </span>
            </span>
            <span>
              <strong>Market Observations:</strong>{" "}
              <span className="mono">
                {dataCoverage.market_observations_count}
                {dataCoverage.latest_trading_date
                  ? ` (latest ${dataCoverage.latest_trading_date})`
                  : ""}
              </span>
            </span>
            <span>
              <strong>Ratios / Valuations:</strong>{" "}
              <span className="mono">
                {dataCoverage.ratio_results_count} / {dataCoverage.eligible_valuation_runs_count}{" "}
                calculated
              </span>
            </span>
            {expectedOutcome && (
              <span>
                <strong>Report Availability:</strong>{" "}
                <span className="mono">{expectedOutcome}</span>
              </span>
            )}
          </div>
          {readinessNotes.length > 0 && classification.onboarding_state === "research_ready" && (
            <p className="muted-text">
              <strong>Partial-Data Notes:</strong> {readinessNotes.join(" ")}
            </p>
          )}
        </div>
      )}

      {classification.onboarding_state !== "research_ready" && (
        <div className="alert-box alert-warn" role="status">
          <strong>Research Gating:</strong>{" "}
          {classification.blocking_reason ??
            "Complete company classification and sector-template assignment before generating a report."}
        </div>
      )}

      {actionError && (
        <div className="alert-box alert-error" role="alert">
          {actionError}
        </div>
      )}

      {classification.onboarding_state === "classification_awaiting_review" && (
        <div className="surface-inset panel-stack">
          <h3 className="sub-heading">Proposed Classification Evidence</h3>
          <div className="meta-grid">
            <span>
              <strong>Source:</strong>{" "}
              <span className="mono">{classification.classification_source ?? "Unavailable"}</span>
            </span>
            <span>
              <strong>Source Reference:</strong>{" "}
              <span className="mono">{classification.source_reference ?? "Unavailable"}</span>
            </span>
            <span>
              <strong>Effective Date:</strong>{" "}
              <span className="mono">{classification.effective_date ?? "Unavailable"}</span>
            </span>
            <span>
              <strong>Review Status:</strong>{" "}
              <span className="mono">{classification.review_status}</span>
            </span>
          </div>
          {classification.source_classification_text && (
            <p className="muted-text">
              <strong>Source Classification Text:</strong>{" "}
              <span className="mono">{classification.source_classification_text}</span>
            </p>
          )}
          {classification.raw_reported_text && (
            <p className="muted-text">
              <strong>Submitted Record Evidence:</strong>{" "}
              <span className="mono">{classification.raw_reported_text}</span>
            </p>
          )}
          <div className="form-actions">
            <button
              type="button"
              className="btn-primary"
              disabled={submitting}
              onClick={() => void handleReview("approve")}
            >
              Approve &amp; Assign Template
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={submitting}
              onClick={() => void handleReview("reject")}
            >
              Reject Classification
            </button>
          </div>
        </div>
      )}

      {classification.onboarding_state === "template_assignment_pending" &&
        classification.applicable_template_id &&
        classification.normalized_record_id && (
          <div className="form-actions">
            <button
              type="button"
              className="btn-primary"
              disabled={submitting}
              onClick={() => void handleAssignTemplate()}
            >
              Assign {classification.applicable_template_id}
            </button>
          </div>
        )}

      {(classification.onboarding_state === "classification_pending" ||
        classification.onboarding_state === "unsupported_classification" ||
        (classification.onboarding_state === "template_assignment_pending" &&
          !classification.normalized_record_id)) && (
        <form
          className="surface-inset panel-stack"
          onSubmit={(e) => void handleSaveClassification(e)}
        >
          <h3 className="sub-heading">Analyst-Reviewed Classification Onboarding</h3>
          <div className="form-grid">
            <div className="field-group">
              <label htmlFor="onboard-sector-input" className="field-label">
                Sector (e.g. Financial Services, Information Technology)
              </label>
              <input
                id="onboard-sector-input"
                type="text"
                className="text-input"
                value={sectorInput}
                onChange={(e) => setSectorInput(e.target.value)}
                placeholder="Financial Services"
              />
            </div>
            <div className="field-group">
              <label htmlFor="onboard-industry-input" className="field-label">
                Industry (e.g. NBFC, IT Services, Manufacturing)
              </label>
              <input
                id="onboard-industry-input"
                type="text"
                className="text-input"
                value={industryInput}
                onChange={(e) => setIndustryInput(e.target.value)}
                placeholder="NBFC"
              />
            </div>
            <div className="field-group">
              <label htmlFor="onboard-notes-input" className="field-label">
                Review Notes / Source Basis
              </label>
              <input
                id="onboard-notes-input"
                type="text"
                className="text-input"
                value={notesInput}
                onChange={(e) => setNotesInput(e.target.value)}
                placeholder="RBI NBFC-IFC registration / exchange filing"
              />
            </div>
          </div>
          <div className="form-actions">
            <button type="submit" className="btn-primary" disabled={submitting}>
              {submitting ? "Saving..." : "Save Analyst Classification & Assign Template"}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
