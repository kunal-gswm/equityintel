"use client";

import { useEffect, useState } from "react";
import { getClassificationCoverage } from "@/lib/api/research";
import type { ClassificationCoverageRead } from "@/types/research";

interface ClassificationCoverageBarProps {
  refreshKey: number;
}

export function ClassificationCoverageBar({ refreshKey }: ClassificationCoverageBarProps) {
  const [coverage, setCoverage] = useState<ClassificationCoverageRead | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      try {
        const data = await getClassificationCoverage(controller.signal);
        setCoverage(data);
        setError(null);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        setError("Classification coverage unavailable.");
      }
    })();
    return () => controller.abort();
  }, [refreshKey]);

  if (error) {
    return <p className="muted-text">{error}</p>;
  }
  if (!coverage) {
    return <p className="muted-text">Loading universe classification coverage...</p>;
  }

  return (
    <div className="surface-inset selected-summary-box" aria-label="Classification coverage overview">
      <div className="meta-grid">
        <span>
          <strong>Companies:</strong> <span className="mono">{coverage.total_companies}</span>
        </span>
        <span>
          <strong>Classified:</strong>{" "}
          <span className="mono">{coverage.classified_companies}</span>
        </span>
        <span>
          <strong>Verified:</strong>{" "}
          <span className="mono">{coverage.verified_classifications}</span>
        </span>
        <span>
          <strong>Awaiting Review:</strong>{" "}
          <span className="mono">{coverage.awaiting_review}</span>
        </span>
        <span>
          <strong>Unsupported:</strong>{" "}
          <span className="mono">{coverage.unsupported_classifications}</span>
        </span>
        <span>
          <strong>Active Assignments:</strong>{" "}
          <span className="mono">{coverage.active_template_assignments}</span>
        </span>
        <span>
          <strong>Research Ready:</strong>{" "}
          <span className="mono">{coverage.research_ready_companies}</span>
        </span>
      </div>
    </div>
  );
}
