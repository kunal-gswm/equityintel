# EQUITYINTEL Task Index

The authoritative task list and acceptance criteria live in [`EQUITYINTEL_Project_Task_Breakdown.docx`](../../EQUITYINTEL_Project_Task_Breakdown.docx).

| Group | Tasks | Scope | Status |
| :--- | :--- | :--- | :--- |
| Foundation | T00–T04 | Repo inspection, structure, FastAPI shell, Next.js shell, smoke checks | Verified |
| Security identity and data | T05 | Company and security master (NSE/BSE, ISIN, symbol history, search) | Verified |
| Security identity and data | T06 | Source registry, retrieval logging, raw/normalized separation, provenance | Verified |
| Security identity and data | T07 | Historical daily OHLCV ingestion (NSE Bhavcopy fixtures, provenance, atomic persistence, query filters) | Verified |
| Security identity and data | T08 | Corporate actions and backward-adjusted OHLCV prices | Verified |
| Security identity and data | T09 | Financial statements data model (periods, line items, provenance) | Verified |
| Security identity and data | T10 | Financial data quality and validation (`fin_quality.v1`) | Verified |
| Fundamental and technical analysis | T11 | Fundamental financial ratios (`ratios.v1`, T10 quality gated) | Verified |
| Fundamental and technical analysis | T12 | Financial growth and trend analytics (`growth.v1`) | Verified |
| Fundamental and technical analysis | T13 | Technical indicators engine (`technicals.v1`) | Verified |
| Valuation and risk | T14 | Sector templates and valuation suitability (`sector_templates.v1`) | Verified |
| Valuation and risk | T15 | Valuation engine Stage 1 (`valuation.v1`: P/E, P/B, FCFF DCF, Residual Income) | Verified |
| Valuation and risk | T16 | Risk analysis and persistent risk register (`risk_register.v1`) | Verified |
| Investor frameworks | T17 | Principles-based framework checklists (`frameworks.v1`) | Verified |
| Research report | T18 | Structured non-AI research report (`research_report.v1`) | Verified |
| Research report | T19 | Deterministic PDF export (`GET /api/v1/reports/{report_id}/pdf`) | Verified |
| Research report | T20 | Connected research dashboard | Verified |
| Hardening | T21 | Research run reproducibility (`repro_manifest.v1`, `reproducibility_hash`, scenario lineage) | Verified |
| Hardening | T22 | Pilot data acquisition & end-to-end validation (IREDA & Infosys) | Remediated / Documented |
| Hardening | T23 | Security & operational hardening (production CORS, provider HTTPS/443 redirect safety, redaction, readiness) | Verified |
| Hardening | T24 | Documentation & portfolio readiness (`README.md`, architecture, data dictionary, setup guide) | Completed |
