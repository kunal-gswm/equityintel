"use client";

import { useState, type FormEvent } from "react";
import { ApiClientError } from "@/lib/api/client";
import { generateResearchReport } from "@/lib/api/research";
import {
  SUPPORTED_SECTION_KEYS,
  type ReportingBasis,
  type ResearchReportDetailRead,
  type ResearchReportGenerateRequest,
  type SupportedSectionKey,
} from "@/types/research";

interface ReportGenerationFormProps {
  companyId: string;
  securityId: string | null;
  onReportGenerated: (report: ResearchReportDetailRead) => void;
}

const SECTION_KEY_LABELS: Record<SupportedSectionKey, string> = {
  cover: "Cover & Scope",
  executive_summary: "Executive Summary",
  financial_analysis: "Financial Analysis & Quality",
  technical_analysis: "Market & Technical Analysis",
  valuation: "Valuation & Assumptions",
  investor_frameworks: "Investor-Principle Checklists",
  risk_register: "Risk Register & Stress Tests",
  limitations_and_methodology: "Limitations, Missing Data & Methodology",
};

export function ReportGenerationForm({
  companyId,
  securityId,
  onReportGenerated,
}: ReportGenerationFormProps) {
  const [asOfDate, setAsOfDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [reportingBasis, setReportingBasis] = useState<"" | ReportingBasis>("");
  const [noteSection, setNoteSection] = useState<SupportedSectionKey>("executive_summary");
  const [noteText, setNoteText] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSubmitting) {
      return;
    }
    if (!asOfDate.trim()) {
      setErrorMsg("As-of date is required.");
      return;
    }

    setErrorMsg(null);
    setIsSubmitting(true);
    try {
      const payload: ResearchReportGenerateRequest = {
        as_of_date: asOfDate.trim(),
        ...(securityId ? { security_id: securityId } : {}),
        ...(reportingBasis ? { reporting_basis: reportingBasis } : {}),
        ...(noteText.trim()
          ? { analyst_notes: { [noteSection]: noteText.trim() } }
          : {}),
      };
      const report = await generateResearchReport(companyId, payload);
      onReportGenerated(report);
    } catch (err) {
      if (err instanceof ApiClientError) {
        if (err.isValidationError) {
          setErrorMsg(`Validation error (422): ${err.detail}`);
        } else if (err.isNotFound) {
          setErrorMsg(`Not found (404): ${err.detail}`);
        } else {
          setErrorMsg(err.detail);
        }
      } else {
        setErrorMsg(
          err instanceof Error ? err.message : "Failed to generate research report.",
        );
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <form className="panel-stack" onSubmit={(e) => void handleSubmit(e)} noValidate>
      <div className="form-grid">
        <div className="field-group">
          <label htmlFor="as-of-date-input" className="field-label">
            As-Of Date (Required)
          </label>
          <input
            id="as-of-date-input"
            type="date"
            className="text-input"
            value={asOfDate}
            onChange={(e) => setAsOfDate(e.target.value)}
            required
          />
        </div>

        <div className="field-group">
          <label htmlFor="reporting-basis-select" className="field-label">
            Reporting Basis (Optional)
          </label>
          <select
            id="reporting-basis-select"
            className="text-input"
            value={reportingBasis}
            onChange={(e) => setReportingBasis(e.target.value as "" | ReportingBasis)}
          >
            <option value="">Auto (backend default)</option>
            <option value="consolidated">Consolidated</option>
            <option value="standalone">Standalone</option>
          </select>
        </div>

        <div className="field-group">
          <label htmlFor="note-section-select" className="field-label">
            Analyst Note Section (Optional)
          </label>
          <select
            id="note-section-select"
            className="text-input"
            value={noteSection}
            onChange={(e) => setNoteSection(e.target.value as SupportedSectionKey)}
          >
            {SUPPORTED_SECTION_KEYS.map((key) => (
              <option key={key} value={key}>
                {SECTION_KEY_LABELS[key]}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="field-group">
        <label htmlFor="analyst-note-textarea" className="field-label">
          Analyst Note (Tagged as Analyst Assumption)
        </label>
        <textarea
          id="analyst-note-textarea"
          className="text-input text-area"
          rows={2}
          value={noteText}
          onChange={(e) => setNoteText(e.target.value)}
          placeholder="Optional analyst commentary for the selected section..."
        />
      </div>

      {errorMsg && (
        <div className="alert-box alert-error" role="alert">
          {errorMsg}
        </div>
      )}

      <div className="action-row">
        <button
          type="submit"
          className="btn-primary"
          disabled={isSubmitting}
        >
          {isSubmitting ? "Generating Report..." : "Generate Research Report"}
        </button>
        <span className="muted-text mono">
          Company: {companyId.slice(0, 8)}
          {securityId ? ` | Security: ${securityId.slice(0, 8)}` : ""}
        </span>
      </div>
    </form>
  );
}
