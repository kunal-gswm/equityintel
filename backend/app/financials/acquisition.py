"""Deterministic financial disclosure acquisition, parsing, normalization, and ingestion."""

from __future__ import annotations

import hashlib
import io
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

import httpx
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.financials.models import FinancialLineItem, FinancialPeriod
from app.growth import service as growth_service
from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.quality import service as quality_service
from app.ratios import service as ratio_service
from app.securities.models import Company, Security

NSE_XBRL_SOURCE_NAME = "NSE Corporate Financial Results (XBRL)"
SEC_EDGAR_FACTS_SOURCE_NAME = "SEC EDGAR XBRL CompanyFacts"
IR_PDF_SOURCE_NAME = "Official Company Investor Relations PDF"

CRORE_DIVISOR = Decimal("10000000")
LAKH_DIVISOR = Decimal("100000")
MILLION_TO_CRORE = Decimal("10")


@dataclass(frozen=True)
class ExtractedLineItem:
    statement_type: str
    metric_key: str
    original_label: str
    reported_value: Decimal
    unit: str


@dataclass
class ExtractedPeriod:
    period_start: date
    period_end: date
    fiscal_year: str
    reporting_frequency: str
    reporting_basis: str
    published_at: datetime | None
    currency: str
    filing_reference: str
    items: list[ExtractedLineItem] = field(default_factory=list)


def _compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_decimal(raw: str | int | float | None) -> Decimal | None:
    if raw is None:
        return None
    text = str(raw).strip().replace(",", "")
    if not text or text in {"-", "--", "NA", "N/A", "nil", "Nil"}:
        return None
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _fiscal_year_label(period_end: date) -> str:
    if period_end.month >= 4:
        start_yr = period_end.year
    else:
        start_yr = period_end.year - 1
    end_yr_short = (start_yr + 1) % 100
    return f"FY{start_yr}-{end_yr_short:02d}"


def _parse_nse_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    text = raw.strip()
    for fmt in (
        "%Y-%m-%d",
        "%d-%b-%Y %H:%M",
        "%d-%b-%Y %H:%M:%S",
        "%d-%b-%Y",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _get_or_create_source(
    db: Session,
    *,
    provider_name: str,
    source_type: str,
    licensing_status: str,
    reference_url: str,
    terms_reference: str,
    description: str,
) -> DataSource:
    existing = db.scalars(
        select(DataSource).where(DataSource.provider_name == provider_name)
    ).first()
    if existing is not None:
        return existing
    src = DataSource(
        provider_name=provider_name,
        source_type=source_type,
        licensing_status=licensing_status,
        reference_url=reference_url,
        terms_reference=terms_reference,
        description=description,
        is_active=True,
    )
    db.add(src)
    db.flush()
    return src


def parse_nse_xbrl_document(
    xml_bytes: bytes,
    *,
    filing_reference: str,
    fallback_basis: str | None = None,
    fallback_published_at: datetime | None = None,
) -> list[ExtractedPeriod]:
    """Parse an NSE INDAS / NBFC_INDAS / BANKING XBRL XML into canonical ExtractedPeriods."""
    root = ET.fromstring(xml_bytes)
    contexts: dict[str, tuple[date | None, date | None, date | None]] = {}
    for el in root:
        if el.tag.endswith("}context"):
            cid = el.attrib.get("id", "")
            per = el.find("{http://www.xbrl.org/2003/instance}period")
            if per is None:
                continue
            sd_txt = per.findtext("{http://www.xbrl.org/2003/instance}startDate")
            ed_txt = per.findtext("{http://www.xbrl.org/2003/instance}endDate")
            inst_txt = per.findtext("{http://www.xbrl.org/2003/instance}instant")
            contexts[cid] = (
                date.fromisoformat(sd_txt.strip()) if sd_txt else None,
                date.fromisoformat(ed_txt.strip()) if ed_txt else None,
                date.fromisoformat(inst_txt.strip()) if inst_txt else None,
            )

    by_ctx: dict[str, dict[str, tuple[str, str | None]]] = {}
    for el in root:
        ctx_ref = el.attrib.get("contextRef")
        if not ctx_ref or not el.text or not el.text.strip():
            continue
        tag = el.tag.split("}")[-1]
        by_ctx.setdefault(ctx_ref, {})[tag] = (el.text.strip(), el.attrib.get("unitRef"))

    # Determine reporting basis & publication date from global tags
    raw_basis = None
    pub_dt = fallback_published_at
    currency = "INR"
    for tags_map in by_ctx.values():
        if "NatureOfReportStandaloneConsolidated" in tags_map:
            raw_basis = tags_map["NatureOfReportStandaloneConsolidated"][0].lower()
        if "DateOfBoardMeetingWhenFinancialResultsWereApproved" in tags_map and pub_dt is None:
            pub_dt = _parse_nse_datetime(
                tags_map["DateOfBoardMeetingWhenFinancialResultsWereApproved"][0]
            )
        if "DescriptionOfPresentationCurrency" in tags_map:
            cur_val = tags_map["DescriptionOfPresentationCurrency"][0].upper()
            if len(cur_val) == 3:
                currency = cur_val

    if raw_basis == "consolidated":
        basis = "consolidated"
    elif raw_basis in {"standalone", "non-consolidated"}:
        basis = "standalone"
    elif fallback_basis in {"consolidated", "standalone"}:
        basis = fallback_basis
    else:
        basis = "standalone"

    def _inr_crore(val_str: str) -> Decimal | None:
        val = _parse_decimal(val_str)
        if val is None:
            return None
        return (val / CRORE_DIVISOR).quantize(Decimal("0.0001"))

    def _pct_val(val_str: str) -> Decimal | None:
        val = _parse_decimal(val_str)
        if val is None:
            return None
        if abs(val) <= Decimal("1"):
            return (val * Decimal("100")).quantize(Decimal("0.0001"))
        return val.quantize(Decimal("0.0001"))

    # Map instant contexts (Balance Sheet) by instant date
    bs_by_date: dict[date, list[ExtractedLineItem]] = {}
    for ctx_ref, tags_map in by_ctx.items():
        _, _, inst_dt = contexts.get(ctx_ref, (None, None, None))
        if inst_dt is None or ctx_ref != "OneI":
            continue
        bs_items: list[ExtractedLineItem] = []

        def _add_bs(
            key: str,
            *tag_names: str,
            _tags: dict[str, tuple[str, str | None]] = tags_map,
            _out: list[ExtractedLineItem] = bs_items,
        ) -> None:
            for tn in tag_names:
                if tn in _tags:
                    v = _inr_crore(_tags[tn][0])
                    if v is not None:
                        _out.append(ExtractedLineItem("balance_sheet", key, tn, v, "crores"))
                        return

        _add_bs("total_assets", "Assets")
        _add_bs("total_equity", "Equity", "ShareholdersFunds")
        _add_bs("total_liabilities", "Liabilities")
        _add_bs("total_equity_and_liabilities", "EquityAndLiabilities", "CapitalAndLiabilities")
        _add_bs(
            "cash_and_equivalents",
            "CashAndCashEquivalents",
            "CashAndBalancesWithReserveBankOfIndia",
        )
        # Total debt = Borrowings + DebtSecurities + SubordinatedLiabilities where available
        debt_parts: list[Decimal] = []
        for debt_tag in (
            "Borrowings",
            "BorrowingsNoncurrent",
            "BorrowingsCurrent",
            "DebtSecurities",
            "SubordinatedLiabilities",
        ):
            if debt_tag in tags_map:
                dv = _inr_crore(tags_map[debt_tag][0])
                if dv is not None:
                    debt_parts.append(dv)
        if debt_parts:
            bs_items.append(
                ExtractedLineItem(
                    "balance_sheet",
                    "total_debt",
                    "Borrowings+DebtSecurities",
                    sum(debt_parts, Decimal("0")).quantize(Decimal("0.0001")),
                    "crores",
                )
            )
        if bs_items:
            bs_by_date[inst_dt] = bs_items

    # Extract duration contexts (`FourD` for annual, `OneD` for quarterly)
    periods: list[ExtractedPeriod] = []
    for ctx_ref in ("FourD", "OneD"):
        if ctx_ref not in by_ctx:
            continue
        tags_map = by_ctx[ctx_ref]
        sd_txt = tags_map.get("DateOfStartOfReportingPeriod", (None, None))[0]
        ed_txt = tags_map.get("DateOfEndOfReportingPeriod", (None, None))[0]
        ctx_sd, ctx_ed, _ = contexts.get(ctx_ref, (None, None, None))
        try:
            p_start = date.fromisoformat(sd_txt) if sd_txt else ctx_sd
            p_end = date.fromisoformat(ed_txt) if ed_txt else ctx_ed
        except ValueError:
            continue
        if p_start is None or p_end is None:
            continue

        days = (p_end - p_start).days + 1
        if 350 <= days <= 380:
            freq = "annual"
        elif 80 <= days <= 100:
            freq = "quarterly"
        elif 170 <= days <= 195:
            freq = "half_yearly"
        else:
            continue

        items: list[ExtractedLineItem] = []

        def _add_is(
            key: str,
            *tag_names: str,
            unit: str = "crores",
            _tags: dict[str, tuple[str, str | None]] = tags_map,
            _out: list[ExtractedLineItem] = items,
        ) -> None:
            for tn in tag_names:
                if tn in _tags:
                    raw_val = _tags[tn][0]
                    val = (
                        _parse_decimal(raw_val)
                        if unit == "per_share"
                        else _pct_val(raw_val)
                        if unit == "percentage"
                        else _inr_crore(raw_val)
                    )
                    if val is not None:
                        _out.append(ExtractedLineItem("income_statement", key, tn, val, unit))
                        return

        _add_is("revenue_from_operations", "RevenueFromOperations", "InterestEarned")
        _add_is("other_income", "OtherIncome")
        _add_is("total_income", "Income")
        _add_is("total_expenses", "Expenses", "ExpenditureExcludingProvisionsAndContingencies")
        _add_is("finance_costs", "FinanceCosts", "InterestExpended")
        _add_is(
            "depreciation_and_amortisation",
            "DepreciationDepletionAndAmortisationExpense",
        )
        _add_is(
            "profit_before_tax",
            "ProfitBeforeTax",
            "ProfitBeforeExtraordinaryItemsAndTax",
            "ProfitLossFromOrdinaryActivitiesBeforeTax",
        )
        _add_is("tax_expense", "TaxExpense")
        _add_is(
            "profit_after_tax",
            "ProfitLossForPeriod",
            "ProfitLossForThePeriod",
            "ProfitLossFromOrdinaryActivitiesAfterTax",
        )
        _add_is(
            "eps",
            "DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
            "DilutedEarningsLossPerShareFromContinuingOperations",
            "DilutedEarningsPerShareAfterExtraordinaryItems",
            "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
            unit="per_share",
        )

        # Net Interest Income for lenders/banks when InterestEarned & InterestExpended are reported
        if "InterestEarned" in tags_map and (
            "FinanceCosts" in tags_map or "InterestExpended" in tags_map
        ):
            ie = _inr_crore(tags_map["InterestEarned"][0])
            exp_tag = "InterestExpended" if "InterestExpended" in tags_map else "FinanceCosts"
            ix = _inr_crore(tags_map[exp_tag][0])
            if ie is not None and ix is not None:
                items.append(
                    ExtractedLineItem(
                        "income_statement",
                        "net_interest_income",
                        f"InterestEarned-{exp_tag}",
                        (ie - ix).quantize(Decimal("0.0001")),
                        "crores",
                    )
                )

        # Cash flow statement items (only when CashFlowsFromUsedInOperatingActivities is present)
        for cf_key, cf_tags in (
            ("operating_cash_flow", ("CashFlowsFromUsedInOperatingActivities",)),
            ("investing_cash_flow", ("CashFlowsFromUsedInInvestingActivities",)),
            ("financing_cash_flow", ("CashFlowsFromUsedInFinancingActivities",)),
            ("fx_effect_on_cash", ("EffectOfExchangeRateChangesOnCashAndCashEquivalents",)),
            ("net_change_in_cash", ("IncreaseDecreaseInCashAndCashEquivalents",)),
            (
                "capital_expenditure",
                (
                    "PurchaseOfTangibleAssetsClassifiedAsInvestingActivities",
                    "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
                ),
            ),
        ):
            for tn in cf_tags:
                if tn in tags_map:
                    cv = _inr_crore(tags_map[tn][0])
                    if cv is not None:
                        items.append(ExtractedLineItem("cash_flow", cf_key, tn, cv, "crores"))
                        break

        # Attach Balance Sheet instant items when instant == period_end
        bs_items = list(bs_by_date.get(p_end, []))
        # Bank NPA / CAR ratios if non-zero or explicitly reported on Standalone
        for bs_key, tag_names, unit in (
            ("gross_npa", ("PercentageOfGrossNpa",), "percentage"),
            ("net_npa", ("PercentageOfNpa", "PercentageOfNetNpa"), "percentage"),
            ("capital_adequacy_ratio", ("CapitalAdequacyRatio", "CET1Ratio"), "percentage"),
        ):
            for tn in tag_names:
                if tn in tags_map:
                    pv = _pct_val(tags_map[tn][0])
                    if pv is not None and pv > Decimal("0"):
                        bs_items.append(ExtractedLineItem("balance_sheet", bs_key, tn, pv, unit))
                        break

        items.extend(bs_items)
        if items:
            periods.append(
                ExtractedPeriod(
                    period_start=p_start,
                    period_end=p_end,
                    fiscal_year=_fiscal_year_label(p_end),
                    reporting_frequency=freq,
                    reporting_basis=basis,
                    published_at=pub_dt,
                    currency=currency,
                    filing_reference=filing_reference,
                    items=items,
                )
            )
    return periods


def parse_sec_edgar_companyfacts(
    json_bytes: bytes,
    *,
    cik: str,
    target_years: set[int] | None = None,
) -> list[ExtractedPeriod]:
    """Extract annual 20-F consolidated INR and diluted-share facts from SEC CompanyFacts JSON."""
    payload = json.loads(json_bytes.decode("utf-8"))
    us_gaap = payload.get("facts", {}).get("us-gaap", {})
    if not us_gaap:
        return []

    concept_map: list[tuple[str, str, list[str], str]] = [
        ("income_statement", "total_income", ["Revenues"], "INR"),
        ("income_statement", "net_interest_income", ["InterestIncomeExpenseNet"], "INR"),
        ("income_statement", "profit_after_tax", ["NetIncomeLoss"], "INR"),
        ("income_statement", "eps", ["EarningsPerShareDiluted"], "INR/shares"),
        (
            "income_statement",
            "weighted_average_diluted_shares",
            ["WeightedAverageNumberOfDilutedSharesOutstanding"],
            "shares",
        ),
        ("balance_sheet", "total_assets", ["Assets"], "INR"),
        ("balance_sheet", "total_liabilities", ["Liabilities"], "INR"),
        ("balance_sheet", "total_equity", ["StockholdersEquity"], "INR"),
        (
            "cash_flow",
            "operating_cash_flow",
            ["NetCashProvidedByUsedInOperatingActivities"],
            "INR",
        ),
        (
            "cash_flow",
            "investing_cash_flow",
            ["NetCashProvidedByUsedInInvestingActivities"],
            "INR",
        ),
        (
            "cash_flow",
            "financing_cash_flow",
            ["NetCashProvidedByUsedInFinancingActivities"],
            "INR",
        ),
    ]

    periods_by_end: dict[date, ExtractedPeriod] = {}
    for stmt_type, metric_key, concept_names, unit_key in concept_map:
        for cname in concept_names:
            cobj = us_gaap.get(cname, {})
            entries = cobj.get("units", {}).get(unit_key, [])
            for row in entries:
                if row.get("form") != "20-F":
                    continue
                end_str = row.get("end")
                filed_str = row.get("filed")
                if not end_str:
                    continue
                p_end = date.fromisoformat(end_str)
                if target_years and p_end.year not in target_years:
                    continue
                start_str = row.get("start")
                if start_str:
                    p_start = date.fromisoformat(start_str)
                    if (p_end - p_start).days + 1 < 350:
                        continue
                else:
                    p_start = date(p_end.year - 1, 4, 1)

                raw_val = _parse_decimal(row.get("val"))
                if raw_val is None:
                    continue
                if unit_key in {"INR", "shares"}:
                    norm_val = (raw_val / CRORE_DIVISOR).quantize(Decimal("0.0001"))
                    norm_unit = "crores"
                else:
                    norm_val = raw_val.quantize(Decimal("0.0001"))
                    norm_unit = "per_share"

                pub_dt = (
                    datetime.fromisoformat(filed_str).replace(tzinfo=UTC) if filed_str else None
                )
                accn = row.get("accn", "")
                filing_ref = f"sec://edgar/CIK{cik}/{accn}"
                ep = periods_by_end.get(p_end)
                if ep is None:
                    ep = ExtractedPeriod(
                        period_start=p_start,
                        period_end=p_end,
                        fiscal_year=_fiscal_year_label(p_end),
                        reporting_frequency="annual",
                        reporting_basis="consolidated",
                        published_at=pub_dt,
                        currency="INR",
                        filing_reference=filing_ref,
                    )
                    periods_by_end[p_end] = ep
                if not any(
                    i.statement_type == stmt_type and i.metric_key == metric_key for i in ep.items
                ):
                    ep.items.append(
                        ExtractedLineItem(stmt_type, metric_key, cname, norm_val, norm_unit)
                    )
    return list(periods_by_end.values())


def extract_metrics_from_pdf_bytes(
    pdf_bytes: bytes,
    *,
    period_start: date,
    period_end: date,
    reporting_frequency: str,
    reporting_basis: str,
    filing_reference: str,
    published_at: datetime | None = None,
    max_pages: int | None = None,
) -> ExtractedPeriod:
    """Extract deterministic financial statement line items from an official IR PDF."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages = reader.pages[:max_pages] if max_pages else reader.pages
    full_text = "\n".join(page.extract_text() or "" for page in pages)

    divisor = Decimal("1")
    unit_label = "crores"
    if re.search(r"(₹|rs\.?|inr)\s*in\s*millions?", full_text, re.I):
        divisor = MILLION_TO_CRORE
    elif re.search(r"(₹|rs\.?|inr)\s*in\s*lakhs?", full_text, re.I):
        divisor = Decimal("100")

    patterns: list[tuple[str, str, str]] = [
        ("income_statement", "revenue_from_operations", r"Revenue\s+from\s+operations"),
        ("income_statement", "other_income", r"Other\s+income"),
        ("income_statement", "total_income", r"Total\s+income"),
        ("income_statement", "total_expenses", r"Total\s+expenses"),
        ("income_statement", "profit_before_tax", r"Profit\s+before\s+tax"),
        (
            "income_statement",
            "profit_after_tax",
            r"Profit\s+(?:for\s+the\s+(?:year|period)|after\s+tax)",
        ),
        ("balance_sheet", "total_assets", r"Total\s+assets"),
        ("balance_sheet", "total_equity", r"Total\s+equity"),
        ("balance_sheet", "total_liabilities", r"Total\s+liabilities"),
        (
            "cash_flow",
            "operating_cash_flow",
            r"Net\s+cash\s+(?:generated\s+from|used\s+in)\s+operating\s+activities",
        ),
    ]

    items: list[ExtractedLineItem] = []
    for stmt_type, metric_key, label_pat in patterns:
        m = re.search(
            rf"({label_pat})\s+([(\-]?\d[\d,]*(?:\.\d+)?\)?)",
            full_text,
            re.IGNORECASE,
        )
        if m:
            raw_val = _parse_decimal(m.group(2))
            if raw_val is not None:
                norm_val = (raw_val / divisor).quantize(Decimal("0.0001"))
                items.append(
                    ExtractedLineItem(
                        stmt_type, metric_key, m.group(1).strip(), norm_val, unit_label
                    )
                )

    return ExtractedPeriod(
        period_start=period_start,
        period_end=period_end,
        fiscal_year=_fiscal_year_label(period_end),
        reporting_frequency=reporting_frequency,
        reporting_basis=reporting_basis,
        published_at=published_at,
        currency="INR",
        filing_reference=filing_reference,
        items=items,
    )


def ingest_extracted_periods(
    db: Session,
    *,
    company: Company,
    security: Security | None,
    source: DataSource,
    raw_bytes: bytes,
    content_type: str,
    source_reference: str,
    transformation_id: str,
    periods: list[ExtractedPeriod],
    run_analytics: bool = True,
) -> dict[str, int]:
    """Persist provenance and idempotently ingest FinancialPeriods + FinancialLineItems."""
    now_utc = datetime.now(UTC)
    checksum = _compute_sha256_bytes(raw_bytes)
    raw_text = raw_bytes.decode("utf-8", errors="replace")

    ret = SourceRetrieval(
        data_source_id=source.id,
        security_id=security.id if security else None,
        retrieved_at=now_utc,
        published_at=max((p.published_at for p in periods if p.published_at), default=None),
        retrieval_status="succeeded",
        source_reference=source_reference,
        payload_checksum=checksum,
        metadata_json={"company_id": str(company.id), "period_count": len(periods)},
    )
    db.add(ret)
    db.flush()

    rp = RawPayload(
        retrieval_id=ret.id,
        content_type=content_type,
        raw_content=raw_text,
        payload_checksum=checksum,
        byte_size=len(raw_bytes),
    )
    db.add(rp)
    db.flush()

    norm = NormalizedRecord(
        data_source_id=source.id,
        retrieval_id=ret.id,
        raw_payload_id=rp.id,
        security_id=security.id if security else None,
        record_domain="financial_statement",
        transformation_id=transformation_id,
        transformed_at=now_utc,
        normalization_status="normalized",
        normalized_data_json={
            "company_id": str(company.id),
            "periods": [
                {
                    "period_end": p.period_end.isoformat(),
                    "reporting_frequency": p.reporting_frequency,
                    "reporting_basis": p.reporting_basis,
                    "item_count": len(p.items),
                }
                for p in periods
            ],
        },
    )
    db.add(norm)
    db.flush()

    created_periods = 0
    created_items = 0
    skipped_items = 0

    for ep in periods:
        existing_period = db.scalars(
            select(FinancialPeriod).where(
                FinancialPeriod.company_id == company.id,
                FinancialPeriod.period_end == ep.period_end,
                FinancialPeriod.reporting_frequency == ep.reporting_frequency,
                FinancialPeriod.reporting_basis == ep.reporting_basis,
            )
        ).first()

        if existing_period is None:
            existing_period = FinancialPeriod(
                company_id=company.id,
                period_start=ep.period_start,
                period_end=ep.period_end,
                fiscal_year=ep.fiscal_year,
                reporting_frequency=ep.reporting_frequency,
                reporting_basis=ep.reporting_basis,
                published_at=ep.published_at,
                currency=ep.currency,
                filing_reference=ep.filing_reference,
                data_source_id=source.id,
                retrieval_id=ret.id,
                normalized_record_id=norm.id,
            )
            db.add(existing_period)
            db.flush()
            created_periods += 1
        else:
            if existing_period.published_at is None and ep.published_at is not None:
                existing_period.published_at = ep.published_at

        existing_keys = {
            (li.statement_type, li.metric_key)
            for li in db.scalars(
                select(FinancialLineItem).where(
                    FinancialLineItem.financial_period_id == existing_period.id
                )
            ).all()
        }
        for item in ep.items:
            if (item.statement_type, item.metric_key) in existing_keys:
                skipped_items += 1
                continue
            existing_keys.add((item.statement_type, item.metric_key))
            db.add(
                FinancialLineItem(
                    financial_period_id=existing_period.id,
                    statement_type=item.statement_type,
                    metric_key=item.metric_key,
                    original_label=item.original_label,
                    reported_value=item.reported_value,
                    unit=item.unit,
                    data_source_id=source.id,
                    retrieval_id=ret.id,
                    normalized_record_id=norm.id,
                )
            )
            created_items += 1

    db.commit()

    if run_analytics and (created_periods > 0 or created_items > 0):
        quality_service.validate_company_financials(db, company.id)
        ratio_service.calculate_ratios_for_company(db, company.id)
        growth_service.calculate_growth_for_company(db, company.id)

    return {
        "created_periods": created_periods,
        "created_items": created_items,
        "skipped_items": skipped_items,
    }


def record_failed_retrieval(
    db: Session,
    *,
    source: DataSource,
    security_id: UUID | None,
    source_reference: str,
    error_detail: str,
) -> SourceRetrieval:
    """Persist an auditable failed retrieval record."""
    ret = SourceRetrieval(
        data_source_id=source.id,
        security_id=security_id,
        retrieved_at=datetime.now(UTC),
        retrieval_status="failed",
        source_reference=source_reference,
        error_detail=error_detail,
    )
    db.add(ret)
    db.commit()
    db.refresh(ret)
    return ret


def acquire_nse_xbrl_for_symbol(
    db: Session,
    symbol: str,
    *,
    max_filings: int = 8,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Discover, download, parse, and ingest NSE XBRL filings for a symbol."""
    sec = db.scalars(
        select(Security).where(Security.exchange == "NSE", Security.symbol == symbol)
    ).first()
    if sec is None:
        raise ValueError(f"NSE security '{symbol}' not found.")
    company = db.get(Company, sec.company_id)
    assert company is not None

    source = _get_or_create_source(
        db,
        provider_name=NSE_XBRL_SOURCE_NAME,
        source_type="EXCHANGE_FILING",
        licensing_status="restricted",
        reference_url=(
            "https://www.nseindia.com/companies-listing/corporate-filings-financial-results"
        ),
        terms_reference=(
            "NSE corporate filings; redistribution restricted without exchange license."
        ),
        description="Official NSE corporate financial results and integrated XBRL filings.",
    )

    own_client = client is None
    http = client or httpx.Client(
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=20,
        follow_redirects=True,
    )
    try:
        candidates: list[tuple[str, str | None, datetime | None]] = []
        seen_urls: set[str] = set()

        r_integ = http.get(
            f"https://www.nseindia.com/api/integrated-filing-results?index=equities&symbol={symbol}"
        )
        if r_integ.status_code == 200:
            for row in r_integ.json().get("data", []):
                xurl = row.get("xbrl")
                if not xurl or "GOVERNANCE" in str(xurl) or xurl in seen_urls:
                    continue
                seen_urls.add(xurl)
                cons = str(row.get("consolidated", "")).lower()
                fb_basis = (
                    "consolidated"
                    if "consolidated" == cons
                    else ("standalone" if cons in {"standalone", "non-consolidated"} else None)
                )
                candidates.append((xurl, fb_basis, _parse_nse_datetime(row.get("filingDate"))))

        r_corp = http.get(
            f"https://www.nseindia.com/api/corporates-financial-results"
            f"?index=equities&period=Quarterly&symbol={symbol}"
            "&from_date=01-01-2024&to_date=31-12-2025"
        )
        if r_corp.status_code == 200 and isinstance(r_corp.json(), list):
            for row in r_corp.json():
                xurl = row.get("xbrl")
                if not xurl or xurl in seen_urls:
                    continue
                seen_urls.add(xurl)
                cons = str(row.get("consolidated", "")).lower()
                fb_basis = (
                    "consolidated"
                    if cons == "consolidated"
                    else ("standalone" if cons in {"standalone", "non-consolidated"} else None)
                )
                candidates.append((xurl, fb_basis, _parse_nse_datetime(row.get("filingDate"))))

        total_periods = 0
        total_items = 0
        files_processed = 0
        for xurl, fb_basis, fb_pub in candidates[:max_filings]:
            try:
                xr = http.get(xurl)
                if xr.status_code != 200:
                    record_failed_retrieval(
                        db,
                        source=source,
                        security_id=sec.id,
                        source_reference=xurl,
                        error_detail=f"HTTP {xr.status_code}",
                    )
                    continue
                extracted = parse_nse_xbrl_document(
                    xr.content,
                    filing_reference=xurl,
                    fallback_basis=fb_basis,
                    fallback_published_at=fb_pub,
                )
                if not extracted:
                    continue
                res = ingest_extracted_periods(
                    db,
                    company=company,
                    security=sec,
                    source=source,
                    raw_bytes=xr.content,
                    content_type="application/xml",
                    source_reference=xurl,
                    transformation_id="nse_xbrl.v1",
                    periods=extracted,
                    run_analytics=False,
                )
                files_processed += 1
                total_periods += res["created_periods"]
                total_items += res["created_items"]
            except Exception as exc:
                db.rollback()
                record_failed_retrieval(
                    db,
                    source=source,
                    security_id=sec.id,
                    source_reference=xurl,
                    error_detail=str(exc),
                )

        if total_periods > 0 or total_items > 0:
            quality_service.validate_company_financials(db, company.id)
            ratio_service.calculate_ratios_for_company(db, company.id)
            growth_service.calculate_growth_for_company(db, company.id)

        return {
            "symbol": symbol,
            "files_processed": files_processed,
            "created_periods": total_periods,
            "created_items": total_items,
        }
    finally:
        if own_client:
            http.close()


def acquire_sec_edgar_for_symbol(
    db: Session,
    symbol: str,
    cik: str,
    *,
    target_years: set[int] | None = None,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Acquire SEC EDGAR XBRL CompanyFacts JSON and ingest annual 20-F periods."""
    sec = db.scalars(
        select(Security).where(Security.exchange == "NSE", Security.symbol == symbol)
    ).first()
    if sec is None:
        raise ValueError(f"NSE security '{symbol}' not found.")
    company = db.get(Company, sec.company_id)
    assert company is not None

    source = _get_or_create_source(
        db,
        provider_name=SEC_EDGAR_FACTS_SOURCE_NAME,
        source_type="EXCHANGE_FILING",
        licensing_status="permitted",
        reference_url="https://www.sec.gov/edgar/searchedgar/companysearch",
        terms_reference="US SEC EDGAR public API; public domain regulatory filings.",
        description="Official US SEC EDGAR XBRL CompanyFacts JSON API.",
    )

    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
    own_client = client is None
    http = client or httpx.Client(
        headers={"User-Agent": "EQUITYINTEL/1.0 (research@equityintel.local)"},
        timeout=25,
    )
    try:
        r = http.get(url)
        if r.status_code != 200:
            record_failed_retrieval(
                db,
                source=source,
                security_id=sec.id,
                source_reference=url,
                error_detail=f"HTTP {r.status_code}",
            )
            return {"symbol": symbol, "created_periods": 0, "created_items": 0}
        periods = parse_sec_edgar_companyfacts(
            r.content,
            cik=cik,
            target_years=target_years or {2024, 2025},
        )
        res = ingest_extracted_periods(
            db,
            company=company,
            security=sec,
            source=source,
            raw_bytes=r.content,
            content_type="application/json",
            source_reference=url,
            transformation_id="sec_edgar_companyfacts.v1",
            periods=periods,
            run_analytics=True,
        )
        return {"symbol": symbol, **res}
    finally:
        if own_client:
            http.close()
