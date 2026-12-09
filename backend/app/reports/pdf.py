"""Deterministic ReportLab PDF renderer for persisted T18 research reports."""

from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.reports.models import ResearchReportRun, ResearchReportSection

_TEXT_DARK = colors.HexColor("#1F2328")
_TEXT_MUTED = colors.HexColor("#5A5E6B")
_BORDER = colors.HexColor("#D7DAE0")
_SURFACE_LIGHT = colors.HexColor("#F5F6F8")
_VIOLET = colors.HexColor("#6D4AFF")
_VIOLET_SOFT = colors.HexColor("#F3F0FF")

_CLAIM_LABELS: dict[str, str] = {
    "reported_fact": "[REPORTED FACT]",
    "calculated_result": "[CALCULATED RESULT]",
    "analyst_assumption": "[ANALYST ASSUMPTION]",
    "interpretation": "[INTERPRETATION]",
}


def _safe_text(value: Any, *, fallback: str = "Unavailable") -> str:
    """Convert arbitrary values to Latin-1-safe escaped text for ReportLab Paragraphs."""
    if value is None:
        return escape(fallback)
    raw = str(value).strip()
    if not raw:
        return escape(fallback)
    normalized = raw.replace("\u20b9", "INR ").replace("\u2014", "-").replace("\u2013", "-")
    latin1_safe = normalized.encode("latin-1", errors="replace").decode("latin-1")
    return escape(latin1_safe)


def _format_ref(ref: dict[str, Any] | None) -> str:
    """Render compact human-readable provenance/formula references."""
    if not ref:
        return "None"
    parts = [f"{k}={v}" for k, v in sorted(ref.items()) if v is not None]
    return ", ".join(parts) if parts else "None"


class _NumberedCanvas(canvas.Canvas):
    """Canvas with invariant PDF output and deterministic running header/footer."""

    def __init__(
        self,
        *args: Any,
        header_title: str,
        as_of_date: str,
        report_id: str,
        checksum: str,
        **kwargs: Any,
    ) -> None:
        kwargs["invariant"] = 1
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict[str, Any]] = []
        self._header_title = header_title
        self._as_of_date = as_of_date
        self._report_id = report_id
        self._checksum = checksum

    def showPage(self) -> None:
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        total_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_chrome(total_pages)
            super().showPage()
        super().save()

    def _draw_chrome(self, total_pages: int) -> None:
        width, height = A4
        margin = 16 * mm
        self.saveState()
        # Running header
        self.setFont("Helvetica", 7.5)
        self.setFillColor(_TEXT_MUTED)
        self.drawString(margin, height - 11 * mm, f"EQUITYINTEL | {self._header_title}")
        self.drawRightString(width - margin, height - 11 * mm, f"As of {self._as_of_date}")
        self.setStrokeColor(_BORDER)
        self.setLineWidth(0.5)
        self.line(margin, height - 13 * mm, width - margin, height - 13 * mm)

        # Running footer
        self.line(margin, 13 * mm, width - margin, 13 * mm)
        self.drawString(
            margin,
            9 * mm,
            f"Report ID: {self._report_id} | Checksum: {self._checksum[:16]}...",
        )
        self.drawRightString(
            width - margin,
            9 * mm,
            f"Page {self._pageNumber} of {total_pages}",
        )
        self.restoreState()


def _build_styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "ReportTitle",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=16,
            leading=20,
            textColor=_TEXT_DARK,
            spaceAfter=4,
        ),
        "subtitle": ParagraphStyle(
            "ReportSubtitle",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=12,
            textColor=_TEXT_MUTED,
            spaceAfter=8,
        ),
        "section_h": ParagraphStyle(
            "SectionHeading",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=11.5,
            leading=15,
            textColor=_VIOLET,
            spaceBefore=8,
            spaceAfter=4,
        ),
        "sub_h": ParagraphStyle(
            "SubHeading",
            parent=base["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=9.5,
            leading=12,
            textColor=_TEXT_DARK,
            spaceBefore=6,
            spaceAfter=3,
        ),
        "body": ParagraphStyle(
            "BodyText",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11.5,
            textColor=_TEXT_DARK,
            spaceAfter=3,
        ),
        "muted": ParagraphStyle(
            "MutedText",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=10.5,
            textColor=_TEXT_MUTED,
            spaceAfter=3,
        ),
        "cell": ParagraphStyle(
            "TableCell",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=7.5,
            leading=9.5,
            textColor=_TEXT_DARK,
        ),
        "cell_bold": ParagraphStyle(
            "TableCellBold",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=7.5,
            leading=9.5,
            textColor=_TEXT_DARK,
        ),
        "claim_assumption": ParagraphStyle(
            "ClaimAssumption",
            parent=base["Normal"],
            fontName="Helvetica-Oblique",
            fontSize=8,
            leading=10.5,
            textColor=_VIOLET,
            spaceAfter=2,
        ),
    }


def _styled_table(
    headers: list[str],
    rows: list[list[str]],
    col_widths: list[float],
    styles: dict[str, ParagraphStyle],
) -> Table:
    data: list[list[Paragraph]] = [[Paragraph(_safe_text(h), styles["cell_bold"]) for h in headers]]
    for row in rows:
        data.append([Paragraph(_safe_text(cell), styles["cell"]) for cell in row])
    tbl = Table(data, colWidths=col_widths, repeatRows=1, splitByRow=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), _VIOLET_SOFT),
                ("TEXTCOLOR", (0, 0), (-1, 0), _TEXT_DARK),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, _SURFACE_LIGHT]),
                ("GRID", (0, 0), (-1, -1), 0.4, _BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return tbl


def _claim_badge(ctype: Any) -> str:
    """Return a visible classification badge without discarding unknown claim types."""
    raw = str(ctype or "interpretation").strip()
    if raw in _CLAIM_LABELS:
        return _CLAIM_LABELS[raw]
    return f"[{raw.upper()}]"


def _consume_claim(
    claims: list[dict[str, Any]],
    consumed: set[int],
    label: str,
    default_type: str,
) -> str:
    """Find a persisted claim by label, mark it consumed, and return its badge."""
    for idx, c in enumerate(claims):
        if idx not in consumed and c.get("label") == label:
            consumed.add(idx)
            return _claim_badge(c.get("claim_type"))
    return _claim_badge(default_type)


def _render_claims_list(
    claims: list[dict[str, Any]],
    styles: dict[str, ParagraphStyle],
) -> list[Any]:
    flow: list[Any] = []
    for c in claims:
        ctype = str(c.get("claim_type") or "interpretation")
        badge = _claim_badge(ctype)
        stmt = _safe_text(c.get("statement"), fallback="")
        label = c.get("label")
        period = c.get("period_or_date")
        unit = c.get("unit")
        ref_txt = _format_ref(c.get("source_ref"))
        meta_parts = []
        if label:
            meta_parts.append(f"Label: {_safe_text(label)}")
        if period:
            meta_parts.append(f"Period/Date: {_safe_text(period)}")
        if unit:
            meta_parts.append(f"Unit: {_safe_text(unit)}")
        if ref_txt != "None":
            meta_parts.append(f"Ref: {_safe_text(ref_txt)}")
        meta_line = " | ".join(meta_parts)
        p_style = styles["claim_assumption"] if ctype == "analyst_assumption" else styles["body"]
        text = f"<b>{escape(badge)}</b> {stmt}"
        if meta_line:
            text += f"<br/><font size='7' color='#5A5E6B'>{meta_line}</font>"
        flow.append(Paragraph(text, p_style))
    return flow


def _render_section_body(
    report: ResearchReportRun,
    sec: ResearchReportSection,
    styles: dict[str, ParagraphStyle],
    avail_width: float,
) -> list[Any]:
    flow: list[Any] = []
    key = sec.section_key
    sc = sec.structured_content_json or {}
    claims = sec.claims_json or []
    consumed: set[int] = set()

    def _remaining_claims() -> list[dict[str, Any]]:
        return [c for idx, c in enumerate(claims) if idx not in consumed]

    if key == "cover":
        sec_info = sc.get("security") or {}
        kv_rows = [
            ["Company Name", str(sc.get("company_name") or "Unavailable")],
            ["Sector", str(sc.get("sector") or "Unavailable")],
            [
                "Exchange & Symbol",
                (
                    f"{sec_info.get('exchange')}:{sec_info.get('symbol')}"
                    if sec_info.get("symbol")
                    else "Unavailable"
                ),
            ],
            ["ISIN", str(sec_info.get("isin") or "Unavailable")],
            ["Template", f"{sc.get('template_id')} (rev {sc.get('template_revision')})"],
            ["Reporting Basis", str(sc.get("reporting_basis") or "Unavailable")],
            ["As-Of Date", str(sc.get("as_of_date") or report.as_of_date.isoformat())],
            ["Report ID", str(report.id)],
            [
                "Catalogue Version",
                f"{report.report_catalogue_version} (rev {report.report_catalogue_revision})",
            ],
            ["Content Checksum", report.content_checksum],
        ]
        flow.append(
            _styled_table(
                ["Field", "Value"],
                kv_rows,
                [avail_width * 0.30, avail_width * 0.70],
                styles,
            )
        )
        flow.append(Spacer(1, 4))
        flow.append(
            Paragraph(
                f"<b>Disclaimer:</b> {_safe_text(sc.get('disclaimer') or report.disclaimer)}",
                styles["muted"],
            )
        )
        if claims:
            flow.append(Spacer(1, 3))
            flow.extend(_render_claims_list(claims, styles))
        return flow

    if key == "executive_summary":
        cov = sc.get("coverage") or {}
        cov_rows = [[k, str(v)] for k, v in sorted(cov.items())]
        if cov_rows:
            flow.append(
                _styled_table(
                    ["Coverage Dimension", "Status / Rules"],
                    cov_rows,
                    [avail_width * 0.38, avail_width * 0.62],
                    styles,
                )
            )
            flow.append(Spacer(1, 4))
        flow.extend(_render_claims_list(claims, styles))
        return flow

    if key == "financial_analysis":
        t10 = sc.get("t10_quality") or {}
        flow.append(
            Paragraph(
                f"Period End: {_safe_text(sc.get('period_end'))} | "
                f"Basis: {_safe_text(sc.get('reporting_basis'))} | "
                f"Currency: {_safe_text(sc.get('currency'))} | "
                f"T10 Rules Evaluated: {_safe_text(t10.get('evaluated_count', 0))} | "
                f"T10 Failed Errors: {_safe_text(t10.get('failed_error_rules') or 'None')}",
                styles["muted"],
            )
        )
        facts = sc.get("reported_facts") or []
        if facts:
            flow.append(Paragraph("Reported Facts (T09)", styles["sub_h"]))
            f_rows = [
                [
                    f"{f.get('statement_type')}.{f.get('metric_key')}",
                    str(f.get("value")) if f.get("value") is not None else "Unavailable",
                    str(f.get("unit") or "Unavailable"),
                    str(f.get("period_end") or "Unavailable"),
                    _consume_claim(
                        claims,
                        consumed,
                        f"{f.get('statement_type')}.{f.get('metric_key')}",
                        "reported_fact",
                    ),
                    _format_ref(f.get("source_ref")),
                ]
                for f in facts
            ]
            flow.append(
                _styled_table(
                    ["Metric", "Value", "Unit", "Period", "Claim", "Provenance"],
                    f_rows,
                    [
                        avail_width * 0.24,
                        avail_width * 0.11,
                        avail_width * 0.10,
                        avail_width * 0.12,
                        avail_width * 0.16,
                        avail_width * 0.27,
                    ],
                    styles,
                )
            )
        calcs = sc.get("calculated_results") or []
        if calcs:
            flow.append(Paragraph("Calculated Ratios & Growth (T11 / T12)", styles["sub_h"]))
            c_rows = [
                [
                    f"{c.get('kind')}.{c.get('id')}",
                    str(c.get("value")) if c.get("value") is not None else "Unavailable",
                    str(c.get("unit") or "Unavailable"),
                    str(c.get("status") or "Unavailable"),
                    str(c.get("period_end") or "Unavailable"),
                    _consume_claim(
                        claims,
                        consumed,
                        f"{c.get('kind')}.{c.get('id')}",
                        "calculated_result",
                    ),
                    _format_ref(c.get("source_ref")),
                ]
                for c in calcs
            ]
            flow.append(
                _styled_table(
                    ["Metric", "Value", "Unit", "Status", "Period", "Claim", "Formula / Ref"],
                    c_rows,
                    [
                        avail_width * 0.21,
                        avail_width * 0.10,
                        avail_width * 0.10,
                        avail_width * 0.11,
                        avail_width * 0.11,
                        avail_width * 0.16,
                        avail_width * 0.21,
                    ],
                    styles,
                )
            )
        rem = _remaining_claims()
        if rem:
            flow.append(Spacer(1, 3))
            flow.extend(_render_claims_list(rem, styles))
        return flow

    if key == "technical_analysis":
        obs = sc.get("latest_market_observation")
        if obs:
            obs_badge = _consume_claim(claims, consumed, "market.latest_close", "reported_fact")
            flow.append(
                _styled_table(
                    ["Trading Date", "Close", "Unit", "Policy", "Claim", "Provenance"],
                    [
                        [
                            str(obs.get("trading_date")),
                            str(obs.get("close")),
                            str(obs.get("unit")),
                            str(obs.get("adjustment_policy")),
                            obs_badge,
                            _format_ref(obs.get("source_ref")),
                        ]
                    ],
                    [
                        avail_width * 0.13,
                        avail_width * 0.11,
                        avail_width * 0.13,
                        avail_width * 0.14,
                        avail_width * 0.16,
                        avail_width * 0.33,
                    ],
                    styles,
                )
            )
            flow.append(Spacer(1, 4))
        inds = sc.get("indicators") or []
        if inds:
            i_rows = [
                [
                    f"{i.get('indicator_id')} ({i.get('parameter_key')})",
                    str(i.get("value")) if i.get("value") is not None else "Unavailable",
                    str(i.get("unit") or "Unavailable"),
                    str(i.get("status") or "Unavailable"),
                    str(i.get("trading_date") or "Unavailable"),
                    _consume_claim(
                        claims,
                        consumed,
                        f"technical.{i.get('indicator_id')}.{i.get('parameter_key')}",
                        "calculated_result",
                    ),
                    _format_ref(i.get("source_ref")),
                ]
                for i in inds
            ]
            flow.append(
                _styled_table(
                    ["Indicator", "Value", "Unit", "Status", "Date", "Claim", "Source Ref"],
                    i_rows,
                    [
                        avail_width * 0.21,
                        avail_width * 0.11,
                        avail_width * 0.11,
                        avail_width * 0.11,
                        avail_width * 0.11,
                        avail_width * 0.16,
                        avail_width * 0.19,
                    ],
                    styles,
                )
            )
        if not obs and not inds:
            flow.append(Paragraph("No market or technical data available.", styles["muted"]))
        rem = _remaining_claims()
        if rem:
            flow.append(Spacer(1, 3))
            flow.extend(_render_claims_list(rem, styles))
        return flow

    if key == "valuation":
        vals = sc.get("valuations") or []
        if vals:
            v_rows = [
                [
                    str(v.get("method_id")),
                    str(v.get("suitability_tier")),
                    str(v.get("status")),
                    (
                        str(v.get("intrinsic_value_per_share"))
                        if v.get("intrinsic_value_per_share") is not None
                        else "Unavailable"
                    ),
                    (
                        str(v.get("multiple_value"))
                        if v.get("multiple_value") is not None
                        else "Unavailable"
                    ),
                    str(v.get("currency") or "Unavailable"),
                    _consume_claim(
                        claims,
                        consumed,
                        f"valuation.{v.get('method_id')}",
                        "calculated_result",
                    ),
                    _format_ref(v.get("source_ref")),
                ]
                for v in vals
            ]
            flow.append(
                _styled_table(
                    [
                        "Method",
                        "Suitability",
                        "Status",
                        "Intrinsic/Sh",
                        "Multiple",
                        "CCY",
                        "Claim",
                        "Ref",
                    ],
                    v_rows,
                    [
                        avail_width * 0.11,
                        avail_width * 0.11,
                        avail_width * 0.11,
                        avail_width * 0.12,
                        avail_width * 0.09,
                        avail_width * 0.07,
                        avail_width * 0.16,
                        avail_width * 0.23,
                    ],
                    styles,
                )
            )
            for v in vals:
                if v.get("assumptions"):
                    a_badge = _consume_claim(
                        claims,
                        consumed,
                        f"valuation.{v.get('method_id')}.assumptions",
                        "analyst_assumption",
                    )
                    flow.append(
                        Paragraph(
                            f"<b>{escape(a_badge)}</b> {escape(str(v.get('method_id')))} "
                            f"assumptions: {_safe_text(v.get('assumptions'))}",
                            styles["claim_assumption"],
                        )
                    )
        else:
            flow.append(Paragraph("No eligible valuation runs available.", styles["muted"]))
        rem = _remaining_claims()
        if rem:
            flow.append(Spacer(1, 3))
            flow.extend(_render_claims_list(rem, styles))
        return flow

    if key == "investor_frameworks":
        fw_res = sc.get("results") or []
        if fw_res:
            r_rows = [
                [
                    str(r.get("framework_id")),
                    str(r.get("criterion_id")),
                    str(r.get("status")),
                    str(r.get("explanation") or ""),
                    str(r.get("period_end") or "Unavailable"),
                    _consume_claim(
                        claims,
                        consumed,
                        f"framework.{r.get('framework_id')}.{r.get('criterion_id')}",
                        "calculated_result",
                    ),
                ]
                for r in fw_res
            ]
            flow.append(
                _styled_table(
                    ["Framework", "Criterion", "Status", "Explanation", "Period", "Claim"],
                    r_rows,
                    [
                        avail_width * 0.16,
                        avail_width * 0.21,
                        avail_width * 0.10,
                        avail_width * 0.27,
                        avail_width * 0.10,
                        avail_width * 0.16,
                    ],
                    styles,
                )
            )
        else:
            flow.append(Paragraph("No eligible framework assessment available.", styles["muted"]))
        na = sc.get("not_applicable_criteria") or []
        if na:
            flow.append(
                Paragraph(
                    f"Inapplicable criteria: {_safe_text([x.get('criterion_id') for x in na])}",
                    styles["muted"],
                )
            )
        rem = _remaining_claims()
        if rem:
            flow.append(Spacer(1, 3))
            flow.extend(_render_claims_list(rem, styles))
        return flow

    if key == "risk_register":
        entries = sc.get("entries") or []
        if entries:
            rk_rows = [
                [
                    str(e.get("rule_id")),
                    str(e.get("risk_category")),
                    str(e.get("assessment_status")),
                    str(e.get("likelihood")),
                    str(e.get("impact")),
                    _consume_claim(
                        claims,
                        consumed,
                        f"risk.{e.get('rule_id')}",
                        "calculated_result",
                    ),
                    _format_ref(e.get("source_ref")),
                ]
                for e in entries
            ]
            flow.append(
                _styled_table(
                    ["Rule ID", "Category", "Status", "Likelihood", "Impact", "Claim", "Ref"],
                    rk_rows,
                    [
                        avail_width * 0.22,
                        avail_width * 0.11,
                        avail_width * 0.13,
                        avail_width * 0.09,
                        avail_width * 0.09,
                        avail_width * 0.16,
                        avail_width * 0.20,
                    ],
                    styles,
                )
            )
        else:
            flow.append(Paragraph("No eligible risk assessment available.", styles["muted"]))
        stresses = sc.get("stress_results") or []
        if stresses:
            flow.append(Paragraph(f"Stress test results: {_safe_text(stresses)}", styles["body"]))
        rem = _remaining_claims()
        if rem:
            flow.append(Spacer(1, 3))
            flow.extend(_render_claims_list(rem, styles))
        return flow

    # Section 8: limitations_and_methodology
    lim_rows = [
        ["Missing Data", ", ".join(sc.get("missing_data") or []) or "None"],
        ["Methodology", _format_ref(sc.get("methodology"))],
        ["Input Snapshot", _format_ref(report.input_snapshot_json)],
        ["Known Limitations", " | ".join(sc.get("limitations") or []) or "None"],
        ["Disclaimer", str(sc.get("disclaimer") or report.disclaimer)],
    ]
    flow.append(
        _styled_table(
            ["Item", "Details"],
            lim_rows,
            [avail_width * 0.25, avail_width * 0.75],
            styles,
        )
    )
    if claims:
        flow.append(Spacer(1, 3))
        flow.extend(_render_claims_list(claims, styles))
    return flow


def render_research_report_pdf(report: ResearchReportRun) -> bytes:
    """Render a persisted T18 ResearchReportRun into deterministic PDF bytes."""
    buf = BytesIO()
    margin = 16 * mm
    avail_width = A4[0] - 2 * margin
    styles = _build_styles()

    sections = sorted(report.sections, key=lambda s: s.section_order)
    cover_sc = next(
        (s.structured_content_json for s in sections if s.section_key == "cover"),
        {},
    )
    company_name = str(cover_sc.get("company_name") or report.company_id)
    sec_info = cover_sc.get("security") or {}
    header_id = (
        f"{company_name} ({sec_info.get('symbol')})" if sec_info.get("symbol") else company_name
    )

    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"EQUITYINTEL Research Report - {company_name}",
        author="EQUITYINTEL",
        subject=f"Structured Non-AI Research Report as of {report.as_of_date.isoformat()}",
        invariant=1,
    )

    story: list[Any] = [
        Paragraph(f"EQUITYINTEL Research Report: {_safe_text(company_name)}", styles["title"]),
        Paragraph(
            f"As-Of Date: {report.as_of_date.isoformat()} | "
            f"Template: {_safe_text(report.template_id)} "
            f"(rev {_safe_text(report.template_revision)}) | "
            f"Report ID: {report.id}",
            styles["subtitle"],
        ),
        HRFlowable(width="100%", thickness=0.8, color=_VIOLET, spaceAfter=8),
    ]

    for sec in sections:
        heading = Paragraph(
            f"{sec.section_order}. {_safe_text(sec.section_title)} "
            f"<font size='8' color='#5A5E6B'>[{_safe_text(sec.coverage_status)}]</font>",
            styles["section_h"],
        )
        summary = Paragraph(_safe_text(sec.summary_text), styles["body"])
        body_elements = _render_section_body(report, sec, styles, avail_width)
        first_body = body_elements[0] if body_elements else Spacer(1, 2)
        story.append(KeepTogether([heading, summary, first_body]))
        if len(body_elements) > 1:
            story.extend(body_elements[1:])
        if sec.missing_data_json:
            story.append(
                Paragraph(
                    f"<b>Section Missing Data:</b> {_safe_text(', '.join(sec.missing_data_json))}",
                    styles["muted"],
                )
            )
        story.append(Spacer(1, 6))

    doc.build(
        story,
        canvasmaker=lambda *args, **kwargs: _NumberedCanvas(
            *args,
            header_title=_safe_text(header_id, fallback=str(report.company_id)),
            as_of_date=report.as_of_date.isoformat(),
            report_id=str(report.id),
            checksum=report.content_checksum,
            **kwargs,
        ),
    )
    return buf.getvalue()
