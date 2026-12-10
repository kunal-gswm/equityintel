import "./ts-loader.mjs";
import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const { ApiClientError, extractFilenameFromContentDisposition } = await import(
  "@/lib/api/client"
);
const {
  fetchReportPdfBlob,
  generateResearchReport,
  getClassificationReviewQueue,
  getReportDetail,
  listReportHistory,
  searchSecurities,
  triggerBrowserBlobDownload,
} = await import("@/lib/api/research");
const {
  buildDefaultPdfFilename,
  formatClaimLabel,
  formatDisplayValue,
  resolveReportPdfFallbackFilename,
  sortSectionsInOrder,
} = await import("@/features/reports/formatters");
const { ReportHistoryList } = await import("@/features/reports/ReportHistoryList");
const { ReportViewer } = await import("@/features/reports/ReportViewer");
const { ReportGenerationForm } = await import("@/features/research/ReportGenerationForm");
const { SecuritySearchPanel } = await import("@/features/research/SecuritySearchPanel");
const { ClassificationReviewQueue } = await import(
  "@/features/research/ClassificationReviewQueue"
);
const { ResearchWorkspace } = await import("@/features/research/ResearchWorkspace");
const { createReportCoordinator } = await import(
  "@/features/research/selectionCoordinator"
);

function makeSampleReport() {
  return {
    id: "11111111-1111-1111-1111-111111111111",
    company_id: "22222222-2222-2222-2222-222222222222",
    security_id: "33333333-3333-3333-3333-333333333333",
    financial_period_id: "44444444-4444-4444-4444-444444444444",
    template_assignment_id: null,
    template_id: "non_financial_operating_company",
    template_revision: "1.0.0",
    as_of_date: "2026-06-01",
    reporting_basis: "consolidated",
    report_catalogue_version: "research_report.v1",
    report_catalogue_revision: "1.0.0",
    input_snapshot_json: { company_id: "22222222-2222-2222-2222-222222222222" },
    data_coverage_json: { financial_analysis: "complete" },
    missing_data_json: ["valuation_runs"],
    limitations_json: ["Non-AI deterministic report"],
    methodology_json: { report_catalogue_version: "research_report.v1" },
    disclaimer: "Informational research only.",
    content_checksum: "abcdef0123456789".repeat(4),
    created_by: "system",
    generated_at: "2026-06-01T10:00:00Z",
    sections: [
      {
        id: "s8",
        report_run_id: "11111111-1111-1111-1111-111111111111",
        section_key: "limitations_and_methodology",
        section_title: "Limitations, Missing Data & Methodology",
        section_order: 8,
        coverage_status: "complete",
        summary_text: "Methodology summary",
        structured_content_json: {},
        claims_json: [
          {
            claim_type: "custom_observation",
            label: "limitations.custom",
            statement: "Custom unknown claim preserved",
            source_ref: { very_long_provenance_id: "prov-" + "x".repeat(48) },
          },
        ],
        missing_data_json: [],
        limitations_json: [],
        generated_at: "2026-06-01T10:00:00Z",
      },
      {
        id: "s1",
        report_run_id: "11111111-1111-1111-1111-111111111111",
        section_key: "cover",
        section_title: "Cover & Scope",
        section_order: 1,
        coverage_status: "complete",
        summary_text: "Cover summary",
        structured_content_json: {},
        claims_json: [
          {
            claim_type: "reported_fact",
            label: "company_identity",
            statement: "Sample Co Ltd",
          },
        ],
        missing_data_json: [],
        limitations_json: [],
        generated_at: "2026-06-01T10:00:00Z",
      },
      {
        id: "s2",
        report_run_id: "11111111-1111-1111-1111-111111111111",
        section_key: "executive_summary",
        section_title: "Executive Summary",
        section_order: 2,
        coverage_status: "partial",
        summary_text: "Exec summary",
        structured_content_json: {},
        claims_json: [
          {
            claim_type: "interpretation",
            label: "executive_summary.overview",
            statement: "Coverage is partial",
          },
        ],
        missing_data_json: ["valuation_runs"],
        limitations_json: [],
        generated_at: "2026-06-01T10:00:00Z",
      },
      {
        id: "s3",
        report_run_id: "11111111-1111-1111-1111-111111111111",
        section_key: "financial_analysis",
        section_title: "Financial Analysis & Quality",
        section_order: 3,
        coverage_status: "complete",
        summary_text: "Financial summary",
        structured_content_json: {
          reported_facts: [
            {
              statement_type: "income_statement",
              metric_key: "revenue_from_operations",
              value: null,
              unit: "crores",
              period_end: "2026-03-31",
              source_ref: { financial_period_id: "44444444-4444-4444-4444-444444444444" },
            },
          ],
          calculated_results: [
            {
              kind: "ratio",
              id: "roe",
              value: "0.22",
              unit: "ratio",
              status: "calculated",
              period_end: "2026-03-31",
              source_ref: { ratio_result_id: "rat-1" },
            },
          ],
        },
        claims_json: [
          {
            claim_type: "calculated_result",
            label: "ratio.roe",
            statement: "ROE is 0.22",
          },
          {
            claim_type: "analyst_assumption",
            label: "financial_analysis.analyst_note",
            statement: "Analyst note on margin",
          },
        ],
        missing_data_json: [],
        limitations_json: [],
        generated_at: "2026-06-01T10:00:00Z",
      },
      {
        id: "s4",
        report_run_id: "11111111-1111-1111-1111-111111111111",
        section_key: "technical_analysis",
        section_title: "Market & Technical Analysis",
        section_order: 4,
        coverage_status: "missing",
        summary_text: "No market data",
        structured_content_json: {},
        claims_json: [],
        missing_data_json: ["market_observation"],
        limitations_json: [],
        generated_at: "2026-06-01T10:00:00Z",
      },
      {
        id: "s5",
        report_run_id: "11111111-1111-1111-1111-111111111111",
        section_key: "valuation",
        section_title: "Valuation & Assumptions",
        section_order: 5,
        coverage_status: "missing",
        summary_text: "No valuation",
        structured_content_json: {},
        claims_json: [],
        missing_data_json: ["valuation_runs"],
        limitations_json: [],
        generated_at: "2026-06-01T10:00:00Z",
      },
      {
        id: "s6",
        report_run_id: "11111111-1111-1111-1111-111111111111",
        section_key: "investor_frameworks",
        section_title: "Investor-Principle Checklists",
        section_order: 6,
        coverage_status: "missing",
        summary_text: "No frameworks",
        structured_content_json: {},
        claims_json: [],
        missing_data_json: ["framework_assessment_run"],
        limitations_json: [],
        generated_at: "2026-06-01T10:00:00Z",
      },
      {
        id: "s7",
        report_run_id: "11111111-1111-1111-1111-111111111111",
        section_key: "risk_register",
        section_title: "Risk Register & Stress Tests",
        section_order: 7,
        coverage_status: "blocked_by_quality",
        summary_text: "Risk blocked",
        structured_content_json: {},
        claims_json: [],
        missing_data_json: ["risk_assessment_run"],
        limitations_json: [],
        generated_at: "2026-06-01T10:00:00Z",
      },
    ],
  };
}

test("formatters distinguish unavailable from zero and preserve unknown claim types", () => {
  assert.equal(formatDisplayValue(null), "Unavailable");
  assert.equal(formatDisplayValue(undefined), "Unavailable");
  assert.equal(formatDisplayValue(""), "Unavailable");
  assert.equal(formatDisplayValue(0), "0");
  assert.equal(formatDisplayValue("0.00"), "0.00");

  assert.equal(formatClaimLabel("reported_fact"), "Reported Fact");
  assert.equal(formatClaimLabel("calculated_result"), "Calculated Result");
  assert.equal(formatClaimLabel("analyst_assumption"), "Analyst Assumption");
  assert.equal(formatClaimLabel("interpretation"), "Interpretation");
  assert.equal(formatClaimLabel("custom_observation"), "custom_observation");
});

test("security search handles matches, empty, multiple listings, network error, and abort", async () => {
  const originalFetch = globalThis.fetch;
  try {
    // 1. Multiple listings (ambiguous)
    globalThis.fetch = async (url) => {
      assert.match(String(url), /\/api\/v1\/securities\/search\?q=RELIANCE/);
      return new Response(
        JSON.stringify({
          query: "RELIANCE",
          resolution_status: "ambiguous",
          matches: [
            {
              security_id: "sec-nse",
              company_id: "comp-1",
              company_common_name: "Reliance",
              company_legal_name: "Reliance Industries Ltd",
              exchange: "NSE",
              symbol: "RELIANCE",
              bse_security_code: null,
              isin: "INE002A01018",
              series: "EQ",
              security_type: "EQUITY",
              listing_status: "ACTIVE",
              match_reason: "symbol",
            },
            {
              security_id: "sec-bse",
              company_id: "comp-1",
              company_common_name: "Reliance",
              company_legal_name: "Reliance Industries Ltd",
              exchange: "BSE",
              symbol: "RELIANCE",
              bse_security_code: "500325",
              isin: "INE002A01018",
              series: "A",
              security_type: "EQUITY",
              listing_status: "ACTIVE",
              match_reason: "symbol",
            },
          ],
        }),
        { status: 200 },
      );
    };
    const res = await searchSecurities("RELIANCE");
    assert.equal(res.resolution_status, "ambiguous");
    assert.equal(res.matches.length, 2);

    // 2. Empty results
    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({ query: "NONE", resolution_status: "not_found", matches: [] }),
        { status: 200 },
      );
    const empty = await searchSecurities("NONE");
    assert.equal(empty.matches.length, 0);

    // 3. Network failure
    globalThis.fetch = async () => {
      throw new TypeError("fetch failed");
    };
    await assert.rejects(() => searchSecurities("RELIANCE"), (err) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.isNetworkError, true);
      return true;
    });

    // 4. Stale request abort propagation
    const ac = new AbortController();
    globalThis.fetch = async (_url, init) => {
      assert.equal(init.signal.aborted, true);
      throw new DOMException("Aborted", "AbortError");
    };
    ac.abort();
    await assert.rejects(() => searchSecurities("OLD", ac.signal), {
      name: "AbortError",
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("report generation, history, detail, and 422/404 handling", async () => {
  const originalFetch = globalThis.fetch;
  try {
    const sample = makeSampleReport();

    // 1. Valid generation payload
    globalThis.fetch = async (url, init) => {
      assert.match(String(url), /\/api\/v1\/reports\/companies\/comp-1\/generate$/);
      assert.equal(init.method, "POST");
      const parsed = JSON.parse(String(init.body));
      assert.equal(parsed.as_of_date, "2026-06-01");
      assert.equal(parsed.security_id, "sec-1");
      return new Response(JSON.stringify(sample), { status: 201 });
    };
    const generated = await generateResearchReport("comp-1", {
      as_of_date: "2026-06-01",
      security_id: "sec-1",
    });
    assert.equal(generated.id, sample.id);

    // 2. HTTP 422 validation error
    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({ detail: "Company comp-1 has an unresolved sector classification." }),
        { status: 422 },
      );
    await assert.rejects(
      () => generateResearchReport("comp-1", { as_of_date: "2026-06-01" }),
      (err) => {
        assert.ok(err instanceof ApiClientError);
        assert.equal(err.isValidationError, true);
        assert.match(err.detail, /unresolved sector classification/);
        return true;
      },
    );

    // 3. History and exact report detail fetch + 404
    globalThis.fetch = async () =>
      new Response(JSON.stringify([sample]), { status: 200 });
    const history = await listReportHistory("comp-1");
    assert.equal(history.length, 1);
    assert.equal(history[0].id, sample.id);

    globalThis.fetch = async () =>
      new Response(JSON.stringify({ detail: "Research report not found." }), { status: 404 });
    await assert.rejects(() => getReportDetail("missing-id"), (err) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.isNotFound, true);
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("PDF export uses report ID endpoint, extracts filename, revokes URL, and handles errors", async () => {
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = async (url) => {
      assert.match(String(url), /\/api\/v1\/reports\/rep-123\/pdf$/);
      return new Response(new Blob(["%PDF-1.4\n"], { type: "application/pdf" }), {
        status: 200,
        headers: {
          "Content-Disposition": 'attachment; filename="PDFEX_2026-06-01_rep-123.pdf"',
        },
      });
    };
    const res = await fetchReportPdfBlob("rep-123", "fallback.pdf");
    assert.equal(res.filename, "PDFEX_2026-06-01_rep-123.pdf");
    assert.equal(await res.blob.text(), "%PDF-1.4\n");

    assert.equal(
      extractFilenameFromContentDisposition(null, "default_name.pdf"),
      "default_name.pdf",
    );
    assert.equal(
      buildDefaultPdfFilename(makeSampleReport(), "RPTOP"),
      "RPTOP_2026-06-01_11111111.pdf",
    );

    // Verify triggerBrowserBlobDownload revokes URL even after click
    let revokedUrl = null;
    let clicked = false;
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    const origDoc = globalThis.document;
    try {
      URL.createObjectURL = () => "blob:mock-url";
      URL.revokeObjectURL = (u) => {
        revokedUrl = u;
      };
      globalThis.document = {
        createElement: () => ({
          style: {},
          click: () => {
            clicked = true;
          },
        }),
        body: {
          appendChild: () => {},
          removeChild: () => {},
        },
      };
      triggerBrowserBlobDownload(res.blob, res.filename);
      assert.equal(clicked, true);
      assert.equal(revokedUrl, "blob:mock-url");
    } finally {
      URL.createObjectURL = origCreate;
      URL.revokeObjectURL = origRevoke;
      globalThis.document = origDoc;
    }

    // 404 PDF error
    globalThis.fetch = async () =>
      new Response(JSON.stringify({ detail: "Research report missing." }), { status: 404 });
    await assert.rejects(() => fetchReportPdfBlob("missing", "fallback.pdf"), (err) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.isNotFound, true);
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("ReportViewer renders 8 ordered sections, 4 claim types, unknown type, Unavailable, and long provenance", () => {
  const report = makeSampleReport();
  const sorted = sortSectionsInOrder(report.sections);
  assert.deepEqual(
    sorted.map((s) => s.section_order),
    [1, 2, 3, 4, 5, 6, 7, 8],
  );

  const html = renderToStaticMarkup(
    React.createElement(ReportViewer, { report, securitySymbol: "SAMPLE" }),
  );
  for (const title of [
    "1. Cover &amp; Scope",
    "2. Executive Summary",
    "3. Financial Analysis &amp; Quality",
    "4. Market &amp; Technical Analysis",
    "5. Valuation &amp; Assumptions",
    "6. Investor-Principle Checklists",
    "7. Risk Register &amp; Stress Tests",
    "8. Limitations, Missing Data &amp; Methodology",
  ]) {
    assert.match(html, new RegExp(title));
  }
  assert.match(html, /Reported Fact/);
  assert.match(html, /Calculated Result/);
  assert.match(html, /Analyst Assumption/);
  assert.match(html, /Interpretation/);
  assert.match(html, /custom_observation/);
  assert.match(html, /Unavailable/);
  assert.match(html, /prov-xxxxxxxxxxxxxxxx/);
  assert.match(html, /Download PDF/);
});

test("ReportHistoryList, SecuritySearchPanel, and ReportGenerationForm render expected states", () => {
  const emptyHistoryHtml = renderToStaticMarkup(
    React.createElement(ReportHistoryList, {
      status: "ok",
      reports: [],
      selectedReportId: null,
      onSelectReport: () => {},
    }),
  );
  assert.match(emptyHistoryHtml, /No persisted research reports found/);

  const errHistoryHtml = renderToStaticMarkup(
    React.createElement(ReportHistoryList, {
      status: "error",
      reports: [],
      selectedReportId: null,
      errorMessage: "History service down",
      onSelectReport: () => {},
      onRetry: () => {},
    }),
  );
  assert.match(errHistoryHtml, /History service down/);
  assert.match(errHistoryHtml, /Retry/);

  const populatedHistoryHtml = renderToStaticMarkup(
    React.createElement(ReportHistoryList, {
      status: "ok",
      reports: [makeSampleReport()],
      selectedReportId: makeSampleReport().id,
      onSelectReport: () => {},
    }),
  );
  assert.match(populatedHistoryHtml, /2026-06-01/);
  assert.match(populatedHistoryHtml, /Viewing/);

  const searchHtml = renderToStaticMarkup(
    React.createElement(SecuritySearchPanel, {
      selectedSecurityId: null,
      onSelectSecurity: () => {},
    }),
  );
  assert.match(searchHtml, /Search NSE \/ BSE Security/);

  const formHtml = renderToStaticMarkup(
    React.createElement(ReportGenerationForm, {
      companyId: "22222222-2222-2222-2222-222222222222",
      securityId: "33333333-3333-3333-3333-333333333333",
      onReportGenerated: () => {},
    }),
  );
  assert.match(formHtml, /As-Of Date \(Required\)/);
  assert.match(formHtml, /Generate Research Report/);
});

test("ReportHistoryList and ReportViewer preserve security identity across NSE, BSE, and company-wide reports", () => {
  const nseSecId = "33333333-3333-3333-3333-333333333333";
  const bseSecId = "55555555-5555-5555-5555-555555555555";

  const nseReport = makeSampleReport();
  const bseReport = {
    ...makeSampleReport(),
    id: "66666666-6666-6666-6666-666666666666",
    security_id: bseSecId,
  };
  const companyWideReport = {
    ...makeSampleReport(),
    id: "77777777-7777-7777-7777-777777777777",
    security_id: null,
  };

  // 1. History preserves all three (NSE, BSE, Company-wide) without filtering
  const multiHistHtml = renderToStaticMarkup(
    React.createElement(ReportHistoryList, {
      status: "ok",
      reports: [nseReport, bseReport, companyWideReport],
      selectedReportId: bseReport.id,
      selectedSecurityId: nseSecId,
      onSelectReport: () => {},
    }),
  );
  assert.match(multiHistHtml, /33333333 \(selected\)/);
  assert.match(multiHistHtml, /55555555/);
  assert.match(multiHistHtml, /Company-wide/);

  // 2. Viewer shows explicit mismatch notice when report security differs from selected listing
  const mismatchHtml = renderToStaticMarkup(
    React.createElement(ReportViewer, {
      report: bseReport,
      selectedSecurityId: nseSecId,
      selectedSecuritySymbol: "RELIANCE_NSE",
    }),
  );
  assert.match(mismatchHtml, /Security Scope Notice/);
  assert.match(mismatchHtml, /55555555-5555-5555-5555-555555555555/);
  assert.match(mismatchHtml, /33333333-3333-3333-3333-333333333333/);

  // 3. Viewer distinguishes company-wide report (security_id = null)
  const cwHtml = renderToStaticMarkup(
    React.createElement(ReportViewer, {
      report: companyWideReport,
      selectedSecurityId: nseSecId,
      selectedSecuritySymbol: "RELIANCE_NSE",
    }),
  );
  assert.match(cwHtml, /Company-wide \(null\)/);
  assert.doesNotMatch(cwHtml, /Security Scope Notice/);

  // 4. PDF fallback filename never uses selectedSecuritySymbol for mismatched or company-wide report
  assert.equal(
    resolveReportPdfFallbackFilename(bseReport, nseSecId, "RELIANCE_NSE"),
    "22222222_2026-06-01_66666666.pdf",
  );
  assert.equal(
    resolveReportPdfFallbackFilename(companyWideReport, nseSecId, "RELIANCE_NSE"),
    "22222222_2026-06-01_77777777.pdf",
  );
  // Matching security uses selected symbol
  assert.equal(
    resolveReportPdfFallbackFilename(nseReport, nseSecId, "RELIANCE_NSE"),
    "RELIANCE_NSE_2026-06-01_11111111.pdf",
  );
  // Report's own cover symbol takes precedence even when selectedSecurityId differs
  const bseWithCoverSymbol = {
    ...bseReport,
    sections: bseReport.sections.map((s) =>
      s.section_key === "cover"
        ? {
            ...s,
            structured_content_json: {
              ...s.structured_content_json,
              security: { exchange: "BSE", symbol: "RELIANCE_BSE" },
            },
          }
        : s,
    ),
  };
  assert.equal(
    resolveReportPdfFallbackFilename(bseWithCoverSymbol, nseSecId, "RELIANCE_NSE"),
    "RELIANCE_BSE_2026-06-01_66666666.pdf",
  );
});

test("getReportDetail propagates AbortError when selection changes mid-flight", async () => {
  const originalFetch = globalThis.fetch;
  try {
    const ac = new AbortController();
    globalThis.fetch = async (_url, init) => {
      assert.equal(init.signal.aborted, true);
      throw new DOMException("Aborted", "AbortError");
    };
    ac.abort();
    await assert.rejects(() => getReportDetail("old-report-id", ac.signal), {
      name: "AbortError",
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("synchronous security-selection invalidation discards deferred stale historical report response", async () => {
  const coord = createReportCoordinator();
  let activeSecurityId = null;
  let displayedReport = null;
  let reportLoadingId = null;

  function selectSecurity(nextSecurityId) {
    const changed = coord.selectSecurity(activeSecurityId, nextSecurityId);
    if (changed) {
      activeSecurityId = nextSecurityId;
      displayedReport = null;
      reportLoadingId = null;
    }
    return changed;
  }

  // 1. Select security A
  assert.equal(selectSecurity("sec-A"), true);
  assert.equal(coord.getSelectionSeq(), 1);
  // Selecting same security A again does NOT increment sequence
  assert.equal(selectSecurity("sec-A"), false);
  assert.equal(coord.getSelectionSeq(), 1);

  // 2. Start opening a historical report under security A with a deferred promise
  let resolveOld;
  let oldSignal;
  const oldPromise = new Promise((resolve) => {
    resolveOld = resolve;
  });
  const oldPending = coord.openHistoricalReport(
    "rep-A",
    async (_id, signal) => {
      oldSignal = signal;
      return oldPromise;
    },
    {
      onLoading: (id) => {
        reportLoadingId = id;
      },
      onSuccess: (report) => {
        displayedReport = report;
      },
      onError: () => {},
    },
  );
  assert.equal(reportLoadingId, "rep-A");

  // 3. Synchronously select security B BEFORE the old request resolves
  assert.equal(selectSecurity("sec-B"), true);
  assert.equal(activeSecurityId, "sec-B");
  assert.equal(oldSignal.aborted, true);
  assert.equal(displayedReport, null);

  // 4. Resolve the old deferred request (even if fetch ignored abort and returned data)
  const reportA = { ...makeSampleReport(), id: "rep-A", security_id: "sec-A" };
  resolveOld(reportA);
  await oldPending;

  // Old report must NOT be displayed under security B
  assert.equal(displayedReport, null);
  assert.equal(activeSecurityId, "sec-B");

  // 5. A new report request under security B completes normally
  const reportB = { ...makeSampleReport(), id: "rep-B", security_id: "sec-B" };
  await coord.openHistoricalReport(
    "rep-B",
    async () => reportB,
    {
      onLoading: (id) => {
        reportLoadingId = id;
      },
      onSuccess: (report) => {
        displayedReport = report;
      },
      onError: () => {},
    },
  );
  assert.equal(displayedReport?.id, "rep-B");
  assert.equal(displayedReport?.security_id, "sec-B");
});

function installDomShim() {
  const prev = {
    document: globalThis.document,
    window: globalThis.window,
    Node: globalThis.Node,
    Element: globalThis.Element,
    HTMLElement: globalThis.HTMLElement,
    HTMLIFrameElement: globalThis.HTMLIFrameElement,
    IS_REACT_ACT_ENVIRONMENT: globalThis.IS_REACT_ACT_ENVIRONMENT,
  };

  class NodeShim {
    constructor(nodeType, nodeName) {
      this.nodeType = nodeType;
      this.nodeName = nodeName;
      this.childNodes = [];
      this.parentNode = null;
      this.style = {};
      this.attributes = new Map();
      this.listeners = new Map();
      this.ownerDocument = null;
    }
    get firstChild() {
      return this.childNodes[0] || null;
    }
    get lastChild() {
      return this.childNodes[this.childNodes.length - 1] || null;
    }
    get nextSibling() {
      if (!this.parentNode) return null;
      const i = this.parentNode.childNodes.indexOf(this);
      return i >= 0 && i + 1 < this.parentNode.childNodes.length
        ? this.parentNode.childNodes[i + 1]
        : null;
    }
    appendChild(child) {
      return this.insertBefore(child, null);
    }
    insertBefore(child, ref) {
      if (child.parentNode) child.parentNode.removeChild(child);
      child.parentNode = this;
      if (!ref) {
        this.childNodes.push(child);
      } else {
        const i = this.childNodes.indexOf(ref);
        if (i >= 0) this.childNodes.splice(i, 0, child);
        else this.childNodes.push(child);
      }
      return child;
    }
    removeChild(child) {
      const i = this.childNodes.indexOf(child);
      if (i >= 0) {
        this.childNodes.splice(i, 1);
        child.parentNode = null;
      }
      return child;
    }
    setAttribute(k, v) {
      this.attributes.set(k, String(v));
      if (k === "id") this.id = String(v);
      if (k === "type") this.type = String(v);
    }
    removeAttribute(k) {
      this.attributes.delete(k);
      if (k === "id") this.id = "";
    }
    getAttribute(k) {
      return this.attributes.get(k) ?? null;
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, new Set());
      this.listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) {
      this.listeners.get(type)?.delete(fn);
    }
    dispatchEvent(ev) {
      ev.target = ev.target || this;
      ev.currentTarget = this;
      for (const fn of this.listeners.get(ev.type) || []) {
        fn(ev);
      }
      if (ev.bubbles && this.parentNode) {
        this.parentNode.dispatchEvent(ev);
      }
      return true;
    }
    set textContent(v) {
      this.childNodes = v
        ? [
            Object.assign(new NodeShim(3, "#text"), {
              nodeValue: String(v),
              data: String(v),
              ownerDocument: this.ownerDocument,
            }),
          ]
        : [];
    }
    get textContent() {
      return this.nodeType === 3
        ? this.nodeValue || ""
        : this.childNodes.map((c) => c.textContent).join("");
    }
  }

  class ElemShim extends NodeShim {
    constructor(tag) {
      super(1, tag.toUpperCase());
      this.tagName = tag.toUpperCase();
      this._value = "";
      this.checked = false;
      this.disabled = false;
      this.id = "";
      this.type = "";
      this.className = "";
    }
    get value() {
      return this._value;
    }
    set value(v) {
      this._value = String(v);
    }
    get options() {
      return this.childNodes.filter((c) => c.tagName === "OPTION");
    }
    focus() {}
    blur() {}
  }

  const doc = {
    nodeType: 9,
    documentElement: new ElemShim("html"),
    body: new ElemShim("body"),
    activeElement: null,
    oninput: null,
    onchange: null,
    createElement(tag) {
      const el = new ElemShim(tag);
      el.ownerDocument = doc;
      return el;
    },
    createElementNS(_ns, tag) {
      return doc.createElement(tag);
    },
    createTextNode(text) {
      const n = new NodeShim(3, "#text");
      n.nodeValue = String(text);
      n.data = String(text);
      n.ownerDocument = doc;
      return n;
    },
    createComment(text) {
      const n = new NodeShim(8, "#comment");
      n.data = String(text);
      n.ownerDocument = doc;
      return n;
    },
    addEventListener() {},
    removeEventListener() {},
  };
  doc.defaultView = globalThis;
  globalThis.document = doc;
  globalThis.window = globalThis;
  globalThis.Node = NodeShim;
  globalThis.Element = ElemShim;
  globalThis.HTMLElement = ElemShim;
  globalThis.HTMLIFrameElement = class {};
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;

  function findAll(root, predicate, acc = []) {
    if (predicate(root)) acc.push(root);
    for (const child of root.childNodes || []) {
      findAll(child, predicate, acc);
    }
    return acc;
  }

  return {
    doc,
    findAll,
    setInputValue(el, val) {
      Object.getOwnPropertyDescriptor(ElemShim.prototype, "value").set.call(
        el,
        val,
      );
      el.dispatchEvent({ type: "input", bubbles: true });
    },
    restore() {
      globalThis.document = prev.document;
      globalThis.window = prev.window;
      globalThis.Node = prev.Node;
      globalThis.Element = prev.Element;
      globalThis.HTMLElement = prev.HTMLElement;
      globalThis.HTMLIFrameElement = prev.HTMLIFrameElement;
      globalThis.IS_REACT_ACT_ENVIRONMENT = prev.IS_REACT_ACT_ENVIRONMENT;
    },
  };
}

test("ResearchWorkspace selection handler synchronously invalidates stale report requests and clears report state", async () => {
  const originalFetch = globalThis.fetch;
  const dom = installDomShim();
  const { createRoot } = await import("react-dom/client");
  const container = dom.doc.createElement("div");
  const root = createRoot(container);

  const matchA = {
    security_id: "sec-A-1111",
    company_id: "comp-A-1111",
    company_legal_name: "Alpha Industries Ltd",
    company_common_name: "Alpha",
    exchange: "NSE",
    symbol: "ALPHA_NSE",
    bse_security_code: null,
    series: "EQ",
    isin: "INE001A01001",
    listing_status: "active",
  };
  const matchB = {
    security_id: "sec-B-2222",
    company_id: "comp-B-2222",
    company_legal_name: "Beta Corp Ltd",
    company_common_name: "Beta",
    exchange: "BSE",
    symbol: "BETA_BSE",
    bse_security_code: "500002",
    series: null,
    isin: "INE002B01002",
    listing_status: "active",
  };

  const reportALatest = {
    ...makeSampleReport(),
    id: "rep-A-latest-0000",
    company_id: matchA.company_id,
    security_id: matchA.security_id,
    sections: makeSampleReport().sections.map((s) =>
      s.section_key === "executive_summary"
        ? { ...s, summary_text: "LATEST REPORT A SUMMARY" }
        : s,
    ),
  };
  const reportAHist = {
    ...makeSampleReport(),
    id: "rep-A-hist-1111",
    company_id: matchA.company_id,
    security_id: matchA.security_id,
    sections: makeSampleReport().sections.map((s) =>
      s.section_key === "executive_summary"
        ? { ...s, summary_text: "STALE REPORT A HIST CONTENT" }
        : s,
    ),
  };
  const reportB = {
    ...makeSampleReport(),
    id: "rep-B-hist-2222",
    company_id: matchB.company_id,
    security_id: matchB.security_id,
    sections: makeSampleReport().sections.map((s) =>
      s.section_key === "executive_summary"
        ? { ...s, summary_text: "FRESH REPORT B CONTENT" }
        : s,
    ),
  };

  let resolveRepA;
  const repADeferred = new Promise((resolve) => {
    resolveRepA = resolve;
  });
  let resolveHistB;
  const histBDeferred = new Promise((resolve) => {
    resolveHistB = resolve;
  });

  globalThis.fetch = async (input) => {
    const url = String(input);
    if (url.includes("/api/v1/securities/search")) {
      return new Response(
        JSON.stringify({
          query: "ALPHA",
          resolution_status: "ambiguous",
          matches: [matchA, matchB],
        }),
        { status: 200 },
      );
    }
    if (url.endsWith(`/api/v1/securities/${matchA.security_id}`)) {
      return new Response(
        JSON.stringify({
          security: {
            id: matchA.security_id,
            company_id: matchA.company_id,
            exchange: matchA.exchange,
            symbol: matchA.symbol,
            bse_security_code: null,
            series: "EQ",
            isin: matchA.isin,
            listing_status: "active",
            is_primary_listing: true,
          },
          company: {
            id: matchA.company_id,
            legal_name: matchA.company_legal_name,
            common_name: matchA.company_common_name,
            sector: "Technology",
          },
        }),
        { status: 200 },
      );
    }
    if (url.endsWith(`/api/v1/securities/${matchB.security_id}`)) {
      return new Response(
        JSON.stringify({
          security: {
            id: matchB.security_id,
            company_id: matchB.company_id,
            exchange: matchB.exchange,
            symbol: matchB.symbol,
            bse_security_code: "500002",
            series: null,
            isin: matchB.isin,
            listing_status: "active",
            is_primary_listing: true,
          },
          company: {
            id: matchB.company_id,
            legal_name: matchB.company_legal_name,
            common_name: matchB.company_common_name,
            sector: "Manufacturing",
          },
        }),
        { status: 200 },
      );
    }
    if (url.endsWith(`/api/v1/reports/companies/${matchA.company_id}/history`)) {
      return new Response(JSON.stringify([reportALatest, reportAHist]), {
        status: 200,
      });
    }
    if (url.endsWith(`/api/v1/reports/companies/${matchB.company_id}/history`)) {
      const items = await histBDeferred;
      return new Response(JSON.stringify(items), { status: 200 });
    }
    if (url.endsWith(`/api/v1/reports/${reportALatest.id}`)) {
      return new Response(JSON.stringify(reportALatest), { status: 200 });
    }
    if (url.endsWith(`/api/v1/reports/${reportAHist.id}`)) {
      // Intentionally ignore AbortSignal to verify sequence guard protects workspace state.
      const data = await repADeferred;
      return new Response(JSON.stringify(data), { status: 200 });
    }
    if (url.endsWith(`/api/v1/reports/${reportB.id}`)) {
      return new Response(JSON.stringify(reportB), { status: 200 });
    }
    return new Response(JSON.stringify({ detail: `Unhandled URL: ${url}` }), {
      status: 404,
    });
  };

  try {
    await React.act(async () => {
      root.render(React.createElement(ResearchWorkspace));
    });

    // Trigger security search and wait for 280ms debounce + fetch
    const searchInput = dom.findAll(
      container,
      (n) => n.tagName === "INPUT" && n.id === "security-search-input",
    )[0];
    assert.ok(searchInput);
    await React.act(async () => {
      dom.setInputValue(searchInput, "ALPHA");
      await new Promise((r) => setTimeout(r, 330));
    });

    const getSelectButtons = () =>
      dom.findAll(
        container,
        (n) =>
          n.tagName === "BUTTON" &&
          (n.textContent === "Select" || n.textContent === "Selected"),
      );

    // 1. Select security A
    await React.act(async () => {
      getSelectButtons()[0].dispatchEvent({ type: "click", bubbles: true });
    });
    assert.match(container.textContent, /Listing:\s*NSE:ALPHA_NSE/);
    assert.match(container.textContent, /LATEST REPORT A SUMMARY/);

    // 2. Start loading historical report for A (rep-A-hist-1111)
    const openButtonsA = dom.findAll(
      container,
      (n) => n.tagName === "BUTTON" && n.textContent === "Open",
    );
    assert.equal(openButtonsA.length, 1);
    await React.act(async () => {
      openButtonsA[0].dispatchEvent({ type: "click", bubbles: true });
    });
    assert.match(container.textContent, /Loading report rep-A-hi/);

    // 3. Select security B BEFORE A's deferred report resolves
    await React.act(async () => {
      getSelectButtons()[1].dispatchEvent({ type: "click", bubbles: true });
    });
    assert.match(container.textContent, /Listing:\s*BSE:BETA_BSE/);
    assert.doesNotMatch(container.textContent, /Loading report/);
    assert.doesNotMatch(container.textContent, /Structured Research Report/);

    // 4. Resolve A's deferred response (ignoring abort)
    await React.act(async () => {
      resolveRepA(reportAHist);
      await Promise.resolve();
    });

    // 5 & 6. A's report is NOT displayed; B remains selected and report state remains cleared
    assert.doesNotMatch(container.textContent, /STALE REPORT A HIST CONTENT/);
    assert.doesNotMatch(container.textContent, /Structured Research Report/);
    assert.doesNotMatch(container.textContent, /Loading report/);
    assert.match(container.textContent, /Listing:\s*BSE:BETA_BSE/);

    // 7. Subsequent report request for B succeeds and displays B's report
    await React.act(async () => {
      resolveHistB([reportB]);
      await Promise.resolve();
    });
    assert.match(container.textContent, /Structured Research Report/);
    assert.match(container.textContent, /FRESH REPORT B CONTENT/);
    assert.match(container.textContent, /Listing:\s*BSE:BETA_BSE/);
    assert.doesNotMatch(container.textContent, /STALE REPORT A HIST CONTENT/);
  } finally {
    await React.act(async () => {
      root.unmount();
    });
    globalThis.fetch = originalFetch;
    dom.restore();
  }
});

test("getClassificationReviewQueue passes search, filter, limit, and offset", async () => {
  const originalFetch = globalThis.fetch;
  try {
    let seenUrl = "";
    globalThis.fetch = async (url) => {
      seenUrl = String(url);
      return new Response(
        JSON.stringify({
          total: 1,
          limit: 20,
          offset: 20,
          filter: "assignment_gap",
          items: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    };
    const res = await getClassificationReviewQueue({
      q: "INFY",
      filter: "assignment_gap",
      limit: 20,
      offset: 20,
    });
    assert.equal(res.total, 1);
    assert.match(seenUrl, /\/api\/v1\/securities\/classification-review-queue\?/);
    assert.match(seenUrl, /q=INFY/);
    assert.match(seenUrl, /filter=assignment_gap/);
    assert.match(seenUrl, /limit=20/);
    assert.match(seenUrl, /offset=20/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("ClassificationReviewQueue renders paginated queue, evidence panel, and confirmation dialog", async () => {
  const dom = installDomShim();
  const { createRoot } = await import("react-dom/client");
  const originalFetch = globalThis.fetch;
  const reviewCalls = [];

  const queueItem = {
    company_id: "comp-wait-1",
    legal_name: "Wait Review Holdings Ltd",
    common_name: "Wait Review",
    isin: "INE999A01011",
    symbols: [
      {
        security_id: "sec-wait-1",
        exchange: "NSE",
        symbol: "WAITCO",
        bse_security_code: null,
        isin: "INE999A01011",
      },
    ],
    sector: "Information Technology",
    industry: "IT Services",
    classification_status: "awaiting_review",
    review_status: "pending_review",
    classification_source: "external_filing",
    onboarding_state: "classification_awaiting_review",
    assignment_status: "unassigned",
    applicable_template_id: "non_financial_operating_company",
    active_assignment_id: null,
    active_assignment_count: 0,
    has_assignment_gap: true,
    source_provider_name: "Controlled Batch Import",
    source_licensing_status: "restricted",
    source_reference: "Annual Report FY25",
    raw_reported_text: "WAITCO,Information Technology,IT Services",
    submitted_record: { sector: "Information Technology", industry: "IT Services" },
    reviewed_by: null,
    review_notes: "Batch import row",
    effective_date: "2026-01-01",
    blocking_reason: "Company classification is awaiting analyst review.",
    attention_reasons: ["awaiting_review", "missing_active_assignment"],
  };

  globalThis.fetch = async (url, init) => {
    const u = String(url);
    if (u.includes("/api/v1/securities/classification-review-queue")) {
      return new Response(
        JSON.stringify({
          total: 1,
          limit: 20,
          offset: 0,
          filter: "needs_attention",
          items: [queueItem],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    if (u.includes("/classification/review")) {
      reviewCalls.push(JSON.parse(String(init?.body ?? "{}")));
      return new Response(
        JSON.stringify({
          ...queueItem,
          classification_status: "verified",
          review_status: "analyst_reviewed",
          onboarding_state: "research_ready",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    throw new Error(`Unexpected fetch URL: ${u}`);
  };

  const container = dom.doc.createElement("div");
  const root = createRoot(container);

  try {
    await React.act(async () => {
      root.render(React.createElement(ClassificationReviewQueue));
      await Promise.resolve();
      await Promise.resolve();
    });

    assert.match(container.textContent, /Wait Review Holdings Ltd/);
    assert.match(container.textContent, /NSE:WAITCO/);
    assert.match(container.textContent, /Showing 1–1 of 1/);

    const inspectBtn = dom
      .findAll(container, (el) => el.tagName === "BUTTON")
      .find((b) => b.textContent?.includes("Inspect"));
    assert.ok(inspectBtn);

    await React.act(async () => {
      inspectBtn.dispatchEvent({ type: "click", bubbles: true });
      await Promise.resolve();
    });

    assert.match(container.textContent, /Recorded Evidence/);
    assert.match(container.textContent, /Annual Report FY25/);

    // Clicking Approve opens confirmation dialog WITHOUT calling API yet
    const approveBtn = dom
      .findAll(container, (el) => el.tagName === "BUTTON")
      .find((b) => b.textContent?.includes("Approve & Assign Template"));
    assert.ok(approveBtn);
    await React.act(async () => {
      approveBtn.dispatchEvent({ type: "click", bubbles: true });
      await Promise.resolve();
    });
    assert.equal(reviewCalls.length, 0);
    assert.match(container.textContent, /Confirm approval of/);

    // Confirming calls review endpoint
    const confirmBtn = dom
      .findAll(container, (el) => el.tagName === "BUTTON")
      .find((b) => b.textContent?.includes("Confirm Approval"));
    assert.ok(confirmBtn);
    await React.act(async () => {
      confirmBtn.dispatchEvent({ type: "click", bubbles: true });
      await Promise.resolve();
      await Promise.resolve();
    });
    assert.equal(reviewCalls.length, 1);
    assert.equal(reviewCalls[0].decision, "approve");
  } finally {
    await React.act(async () => {
      root.unmount();
    });
    globalThis.fetch = originalFetch;
    dom.restore();
  }
});
