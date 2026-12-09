# ADR-0016: Deterministic Research Report PDF Export

Status: Accepted  
Date: 2026-12-09  
Task: T19 — PDF Export  
Prerequisites: T18 (`ResearchReportRun`, `ResearchReportSection`, `ADR-0015`)

---

## 1. Context and Source of Truth

T19 adds deterministic PDF export for persisted T18 structured research reports (`ResearchReportRun` and `ResearchReportSection`).

The PDF renderer reads **only** the persisted T18 report record and its ordered sections. It never queries upstream financial, market, technical, valuation, risk, or framework services, never recalculates any figure, and never mutates `ResearchReportRun`, `ResearchReportSection`, `input_snapshot_json`, or `content_checksum`.

---

## 2. Library Selection: ReportLab

`reportlab` (`>=4.2.0`) is selected as the sole runtime PDF dependency because:

- It is pure Python and runs deterministically inside the existing FastAPI backend without headless browsers, Playwright, Node sidecars, or external rendering services.
- `reportlab.platypus` (`SimpleDocTemplate`, `Paragraph`, `Table(repeatRows=1, splitByRow=1)`, `KeepTogether`) natively handles multi-page tables, repeating headers, text wrapping, and heading-with-content pagination.

---

## 3. On-Demand vs Persistent Storage Decision

PDFs are generated **on demand** by `GET /api/v1/reports/{report_id}/pdf` rather than stored in a new database table or object store:

- The persisted T18 `ResearchReportRun` + `ResearchReportSection` + `content_checksum` is already the immutable source of truth.
- On-demand rendering avoids schema migrations, stale cached PDFs, and storage-sync complexity while remaining fast for single-company research reports.

---

## 4. API Contract

- `GET /api/v1/reports/{report_id}/pdf`
  - Returns `200 OK` with `Content-Type: application/pdf` and `Content-Disposition: attachment; filename="<identifier>_<as_of_date>_<short_id>.pdf"`.
  - Returns `404 Not Found` if `report_id` does not exist.
  - Returns `500 Internal Server Error` if PDF rendering fails unexpectedly.

---

## 5. Layout, Visual Design, and Pagination

- **Palette**: White page background, dark/medium grey typography (`#1F2328`, `#5A5E6B`), subtle grey borders (`#D7DAE0`), and restrained violet accents (`#6D4AFF`, `#F3F0FF`) aligned with the workspace palette.
- **Section Order**: Renders all 8 T18 sections in persisted `section_order` (`cover`, `executive_summary`, `financial_analysis`, `technical_analysis`, `valuation`, `investor_frameworks`, `risk_register`, `limitations_and_methodology`).
- **Claim Classification**: Preserves and visually distinguishes `[REPORTED FACT]`, `[CALCULATED RESULT]`, `[ANALYST ASSUMPTION]`, and `[INTERPRETATION]`.
- **Pagination**: Uses `A4` pages with running headers (company/report identifier, `as_of_date`) and footers (`report_id`, `content_checksum` prefix, `Page X of Y`), `repeatRows=1` on multi-page tables, and `KeepTogether` on section headers + opening blocks.
- **Missing Values**: Missing or `None` values are explicitly rendered as `Unavailable`, never `0`.

---

## 6. Determinism Strategy and Limitations

- **Determinism**: Uses `reportlab.pdfgen.canvas.Canvas(..., invariant=1)` so ReportLab omits wall-clock PDF generation timestamps and random internal document IDs, and sorts all dictionary/section iterations deterministically.
- **Limitations**:
  - Byte-for-byte identity across different ReportLab library versions or host font environments is not guaranteed; therefore, tests verify deterministic rendered text/structure and verify that repeated exports never mutate `ResearchReportRun` or `content_checksum`.
  - Standard built-in `Helvetica` font supports Latin-1 (`WinAnsiEncoding`); if a Unicode TrueType font (e.g., `DejaVuSans.ttf`) is unavailable on the host, non-Latin-1 characters (such as `₹`) are normalized to ASCII equivalents (`INR `) rather than failing or rendering tofu glyphs.
  - The PDF is not cryptographically signed; traceability relies on the embedded `report_id` and T18 `content_checksum`.
