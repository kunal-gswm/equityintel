"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";

import { ApiClientError } from "@/lib/api/client";
import {
  assignSectorTemplate,
  getClassificationReviewQueue,
  reviewCompanyClassification,
  upsertCompanyClassification,
} from "@/lib/api/research";
import type {
  ClassificationQueueFilter,
  ClassificationQueueItemRead,
  SecuritySearchMatch,
} from "@/types/research";

interface ClassificationReviewQueueProps {
  onOpenSecurityInResearch?: (match: SecuritySearchMatch) => void;
  onQueueUpdated?: () => void;
}

const FILTER_OPTIONS: { value: ClassificationQueueFilter; label: string }[] = [
  { value: "needs_attention", label: "Needs attention" },
  { value: "awaiting_review", label: "Awaiting review" },
  { value: "ambiguous", label: "Ambiguous" },
  { value: "assignment_gap", label: "Assignment gap" },
  { value: "unsupported", label: "Unsupported" },
  { value: "pending", label: "Pending / rejected" },
  { value: "all", label: "All companies" },
];

const PAGE_SIZE = 20;

export function ClassificationReviewQueue({
  onOpenSecurityInResearch,
  onQueueUpdated,
}: ClassificationReviewQueueProps) {
  const [queryInput, setQueryInput] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [filter, setFilter] = useState<ClassificationQueueFilter>("needs_attention");
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [items, setItems] = useState<ClassificationQueueItemRead[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [selected, setSelected] = useState<ClassificationQueueItemRead | null>(null);
  const [sectorInput, setSectorInput] = useState("");
  const [industryInput, setIndustryInput] = useState("");
  const [sourceKind, setSourceKind] = useState<"external_filing" | "exchange_disclosure">(
    "external_filing",
  );
  const [sourceRefInput, setSourceRefInput] = useState("");
  const [notesInput, setNotesInput] = useState("");
  const [confirmDecision, setConfirmDecision] = useState<"approve" | "reject" | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  const syncSelectedForm = useCallback((item: ClassificationQueueItemRead) => {
    setSelected(item);
    setSectorInput(item.sector ?? "");
    setIndustryInput(item.industry ?? "");
    setSourceRefInput(item.source_reference ?? "");
    setNotesInput(item.review_notes ?? "");
    setConfirmDecision(null);
    setActionError(null);
    setActionSuccess(null);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setLoadError(null);

    getClassificationReviewQueue(
      { q: appliedQuery, filter, limit: PAGE_SIZE, offset },
      controller.signal,
    )
      .then((res) => {
        if (controller.signal.aborted) {
          return;
        }
        setTotal(res.total);
        setItems(res.items);
        if (selected) {
          const updated = res.items.find((i) => i.company_id === selected.company_id);
          if (updated) {
            setSelected(updated);
          }
        }
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        setLoadError(
          err instanceof ApiClientError
            ? err.detail
            : "Failed to load classification review queue.",
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [appliedQuery, filter, offset, reloadSeq]);

  function handleSearchSubmit(e: FormEvent) {
    e.preventDefault();
    setOffset(0);
    setAppliedQuery(queryInput);
  }

  async function handleSubmitForReview(e: FormEvent) {
    e.preventDefault();
    if (!selected || submitting) {
      return;
    }
    if (!sectorInput.trim() && !industryInput.trim()) {
      setActionError("Enter at least a sector or industry before submitting for review.");
      return;
    }
    if (!sourceRefInput.trim()) {
      setActionError("A source reference is required to submit classification evidence.");
      return;
    }
    setSubmitting(true);
    setActionError(null);
    setActionSuccess(null);
    try {
      await upsertCompanyClassification(selected.company_id, {
        sector: sectorInput.trim() || null,
        industry: industryInput.trim() || null,
        classification_source: sourceKind,
        source_reference: sourceRefInput.trim(),
        require_review: true,
        auto_assign_template: false,
        notes: notesInput.trim() || "Submitted via classification review queue",
      });
      setActionSuccess("Classification submitted for analyst review.");
      setConfirmDecision(null);
      setReloadSeq((s) => s + 1);
      onQueueUpdated?.();
    } catch (err) {
      setActionError(
        err instanceof ApiClientError ? err.detail : "Failed to submit classification.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleConfirmedReview(decision: "approve" | "reject") {
    if (!selected || submitting) {
      return;
    }
    if (decision === "approve" && !notesInput.trim() && !sourceRefInput.trim() && !selected.source_reference) {
      setActionError(
        "Supporting evidence (source reference or review notes) is required before approval.",
      );
      return;
    }
    setSubmitting(true);
    setActionError(null);
    setActionSuccess(null);
    try {
      const updated = await reviewCompanyClassification(selected.company_id, {
        decision,
        sector: decision === "approve" ? sectorInput.trim() || selected.sector : undefined,
        industry: decision === "approve" ? industryInput.trim() || selected.industry : undefined,
        source_reference: sourceRefInput.trim() || undefined,
        review_notes:
          notesInput.trim() ||
          (decision === "reject" ? "Rejected during analyst review" : undefined),
        assign_template: decision === "approve",
      });
      setConfirmDecision(null);
      setActionSuccess(
        decision === "approve"
          ? `Classification approved (${updated.onboarding_state}).`
          : "Classification rejected and reverted to pending.",
      );
      setReloadSeq((s) => s + 1);
      onQueueUpdated?.();
    } catch (err) {
      setActionError(
        err instanceof ApiClientError ? err.detail : "Failed to record analyst decision.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleAssignTemplate() {
    if (!selected || !selected.applicable_template_id || submitting) {
      return;
    }
    setSubmitting(true);
    setActionError(null);
    setActionSuccess(null);
    try {
      await assignSectorTemplate(selected.company_id, {
        template_id: selected.applicable_template_id,
        assignment_reason:
          notesInput.trim() || "Analyst-confirmed template assignment via review queue",
        effective_date: new Date().toISOString().slice(0, 10),
        assignment_source: "manual",
      });
      setActionSuccess(`Assigned template '${selected.applicable_template_id}'.`);
      setReloadSeq((s) => s + 1);
      onQueueUpdated?.();
    } catch (err) {
      setActionError(
        err instanceof ApiClientError ? err.detail : "Failed to assign sector template.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  const pageStart = total === 0 ? 0 : offset + 1;
  const pageEnd = Math.min(offset + items.length, total);

  return (
    <section className="surface-card panel-stack" aria-labelledby="review-queue-heading">
      <div className="panel-header">
        <div>
          <h2 id="review-queue-heading" className="section-heading">
            Classification Review Queue
          </h2>
          <p className="muted-text">
            Paginated queue for pending, awaiting-review, ambiguous, unsupported, and
            missing-assignment companies.
          </p>
        </div>
        <span className="mono muted-text">
          Showing {pageStart}–{pageEnd} of {total}
        </span>
      </div>

      <form className="form-grid" onSubmit={handleSearchSubmit}>
        <div className="field-group">
          <label htmlFor="queue-search-input" className="field-label">
            Search Symbol, Company, or ISIN
          </label>
          <input
            id="queue-search-input"
            type="text"
            className="text-input"
            value={queryInput}
            onChange={(e) => setQueryInput(e.target.value)}
            placeholder="INFY, IREDA, INE009A01021..."
          />
        </div>
        <div className="field-group">
          <label htmlFor="queue-filter-select" className="field-label">
            Queue Filter
          </label>
          <select
            id="queue-filter-select"
            className="select-input"
            value={filter}
            onChange={(e) => {
              setFilter(e.target.value as ClassificationQueueFilter);
              setOffset(0);
            }}
          >
            {FILTER_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>
        <div className="form-actions">
          <button type="submit" className="btn-primary">
            Filter Queue
          </button>
          {appliedQuery && (
            <button
              type="button"
              className="btn-secondary"
              onClick={() => {
                setQueryInput("");
                setAppliedQuery("");
                setOffset(0);
              }}
            >
              Clear
            </button>
          )}
        </div>
      </form>

      {loadError && (
        <div className="alert-box alert-error" role="alert">
          {loadError}
        </div>
      )}

      {loading ? (
        <p className="muted-text">Loading classification review queue...</p>
      ) : items.length === 0 ? (
        <p className="muted-text">No companies match the current review queue filter.</p>
      ) : (
        <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>Company</th>
                <th>Symbols</th>
                <th>Classification</th>
                <th>Review / State</th>
                <th>Assignment</th>
                <th>Source</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const isSelected = selected?.company_id === item.company_id;
                return (
                  <tr key={item.company_id}>
                    <td>
                      <div>{item.legal_name}</div>
                      {item.isin && <div className="mono muted-text">{item.isin}</div>}
                    </td>
                    <td className="mono">
                      {item.symbols.length > 0
                        ? item.symbols.map((s) => `${s.exchange}:${s.symbol}`).join(", ")
                        : "—"}
                    </td>
                    <td>
                      <div>{item.sector ?? "Unavailable"}</div>
                      <div className="muted-text">{item.industry ?? "Unavailable"}</div>
                    </td>
                    <td>
                      <div className="mono">{item.classification_status}</div>
                      <div className="muted-text mono">{item.review_status}</div>
                    </td>
                    <td>
                      <div className="mono">{item.applicable_template_id ?? "Unassigned"}</div>
                      <div className="muted-text mono">
                        {item.has_assignment_gap
                          ? item.attention_reasons.join(", ")
                          : item.assignment_status}
                      </div>
                    </td>
                    <td>
                      <div>{item.source_provider_name ?? item.classification_source ?? "None"}</div>
                      {item.source_licensing_status && (
                        <div className="mono muted-text">{item.source_licensing_status}</div>
                      )}
                    </td>
                    <td>
                      <button
                        type="button"
                        className={isSelected ? "btn-primary" : "btn-secondary"}
                        onClick={() => syncSelectedForm(item)}
                      >
                        {isSelected ? "Selected" : "Inspect"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="form-actions">
        <button
          type="button"
          className="btn-secondary"
          disabled={offset === 0 || loading}
          onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
        >
          Previous
        </button>
        <button
          type="button"
          className="btn-secondary"
          disabled={offset + PAGE_SIZE >= total || loading}
          onClick={() => setOffset((o) => o + PAGE_SIZE)}
        >
          Next
        </button>
      </div>

      {selected && (
        <div className="surface-inset panel-stack" aria-labelledby="selected-review-heading">
          <div className="panel-header">
            <div>
              <h3 id="selected-review-heading" className="sub-heading">
                {selected.legal_name}
              </h3>
              <p className="muted-text mono">
                {selected.isin ?? "No ISIN"} ·{" "}
                {selected.symbols.map((s) => `${s.exchange}:${s.symbol}`).join(", ") || "No listings"}
              </p>
            </div>
            {onOpenSecurityInResearch && selected.symbols.length > 0 && (
              <button
                type="button"
                className="btn-secondary"
                onClick={() => {
                  const first = selected.symbols[0];
                  onOpenSecurityInResearch({
                    security_id: first.security_id,
                    company_id: selected.company_id,
                    company_legal_name: selected.legal_name,
                    company_common_name: selected.common_name,
                    isin: first.isin ?? selected.isin ?? "",
                    exchange: first.exchange,
                    symbol: first.symbol,
                    bse_security_code: first.bse_security_code ?? null,
                    series: "EQ",
                    security_type: "EQUITY",
                    listing_status: "ACTIVE",
                    match_reason: "symbol",
                  });
                }}
              >
                Open in Research Workspace
              </button>
            )}
          </div>

          <div className="meta-grid">
            <span>
              <strong>Classification Status:</strong>{" "}
              <span className="mono">{selected.classification_status}</span>
            </span>
            <span>
              <strong>Review Status:</strong>{" "}
              <span className="mono">{selected.review_status}</span>
            </span>
            <span>
              <strong>Active Assignment Count:</strong>{" "}
              <span className="mono">{selected.active_assignment_count}</span>
            </span>
            <span>
              <strong>Source Licensing:</strong>{" "}
              <span className="mono">{selected.source_licensing_status ?? "None"}</span>
            </span>
          </div>

          {selected.attention_reasons.length > 0 && (
            <div className="alert-box alert-info" role="status">
              Attention reasons: <span className="mono">{selected.attention_reasons.join(", ")}</span>
              {selected.blocking_reason ? ` — ${selected.blocking_reason}` : ""}
            </div>
          )}

          {(selected.source_reference || selected.raw_reported_text || selected.submitted_record) && (
            <div className="surface-card panel-stack">
              <strong>Recorded Evidence</strong>
              <p className="muted-text">
                <strong>Source Reference:</strong>{" "}
                <span className="mono">{selected.source_reference ?? "Unavailable"}</span>
              </p>
              {selected.raw_reported_text && (
                <p className="muted-text">
                  <strong>Raw Reported Evidence:</strong>{" "}
                  <span className="mono">{selected.raw_reported_text}</span>
                </p>
              )}
              {selected.submitted_record && (
                <p className="muted-text">
                  <strong>Submitted Record:</strong>{" "}
                  <span className="mono">{JSON.stringify(selected.submitted_record)}</span>
                </p>
              )}
            </div>
          )}

          {actionError && (
            <div className="alert-box alert-error" role="alert">
              {actionError}
            </div>
          )}
          {actionSuccess && (
            <div className="alert-box alert-info" role="status">
              {actionSuccess}
            </div>
          )}

          <form className="panel-stack" onSubmit={(e) => void handleSubmitForReview(e)}>
            <div className="form-grid">
              <div className="field-group">
                <label htmlFor="rq-sector-input" className="field-label">
                  Sector
                </label>
                <input
                  id="rq-sector-input"
                  type="text"
                  className="text-input"
                  value={sectorInput}
                  onChange={(e) => setSectorInput(e.target.value)}
                  placeholder="Financial Services"
                />
              </div>
              <div className="field-group">
                <label htmlFor="rq-industry-input" className="field-label">
                  Industry
                </label>
                <input
                  id="rq-industry-input"
                  type="text"
                  className="text-input"
                  value={industryInput}
                  onChange={(e) => setIndustryInput(e.target.value)}
                  placeholder="NBFC"
                />
              </div>
              <div className="field-group">
                <label htmlFor="rq-source-kind" className="field-label">
                  Submission Source
                </label>
                <select
                  id="rq-source-kind"
                  className="select-input"
                  value={sourceKind}
                  onChange={(e) =>
                    setSourceKind(e.target.value as "external_filing" | "exchange_disclosure")
                  }
                >
                  <option value="external_filing">external_filing</option>
                  <option value="exchange_disclosure">exchange_disclosure</option>
                </select>
              </div>
              <div className="field-group">
                <label htmlFor="rq-source-ref" className="field-label">
                  Supporting Source Reference
                </label>
                <input
                  id="rq-source-ref"
                  type="text"
                  className="text-input"
                  value={sourceRefInput}
                  onChange={(e) => setSourceRefInput(e.target.value)}
                  placeholder="NSE/BSE filing URL or annual report section"
                />
              </div>
              <div className="field-group">
                <label htmlFor="rq-notes-input" className="field-label">
                  Analyst Review Notes
                </label>
                <input
                  id="rq-notes-input"
                  type="text"
                  className="text-input"
                  value={notesInput}
                  onChange={(e) => setNotesInput(e.target.value)}
                  placeholder="Evidence summary and classification rationale"
                />
              </div>
            </div>

            <div className="form-actions">
              <button type="submit" className="btn-secondary" disabled={submitting}>
                Submit for Review
              </button>
              <button
                type="button"
                className="btn-primary"
                disabled={submitting}
                onClick={() => {
                  setActionError(null);
                  setConfirmDecision("approve");
                }}
              >
                Approve &amp; Assign Template
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={submitting}
                onClick={() => {
                  setActionError(null);
                  setConfirmDecision("reject");
                }}
              >
                Reject Classification
              </button>
              {selected.has_assignment_gap &&
                selected.applicable_template_id &&
                !selected.attention_reasons.includes("legacy_classification_unreviewed") && (
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={submitting}
                    onClick={() => void handleAssignTemplate()}
                  >
                    Assign {selected.applicable_template_id}
                  </button>
                )}
            </div>
          </form>

          {confirmDecision && (
            <div className="alert-box alert-info panel-stack" role="dialog" aria-label="Confirm classification decision">
              <p>
                {confirmDecision === "approve"
                  ? `Confirm approval of (${sectorInput || selected.sector || "—"}, ${industryInput || selected.industry || "—"}) for ${selected.legal_name}?`
                  : `Confirm rejection of classification for ${selected.legal_name}? This will clear sector/industry and deactivate any current template assignment.`}
              </p>
              <div className="form-actions">
                <button
                  type="button"
                  className="btn-primary"
                  disabled={submitting}
                  onClick={() => void handleConfirmedReview(confirmDecision)}
                >
                  {confirmDecision === "approve" ? "Confirm Approval" : "Confirm Rejection"}
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={submitting}
                  onClick={() => setConfirmDecision(null)}
                >
                  Cancel
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
