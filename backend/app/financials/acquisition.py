"""Deterministic financial disclosure acquisition, parsing, normalization, and ingestion."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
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
    warnings: list[str] = field(default_factory=list)


def encode_raw_payload(raw_bytes: bytes, content_type: str) -> tuple[str, str]:
    """Encode raw bytes losslessly for Text storage, using base64 for binary/non-UTF-8."""
    ct_lower = content_type.lower()
    is_binary_ct = any(
        ct_lower.startswith(prefix)
        for prefix in ("application/pdf", "application/octet-stream", "application/zip")
    )
    if not is_binary_ct:
        try:
            text = raw_bytes.decode("utf-8")
            if text.encode("utf-8") == raw_bytes:
                return text, content_type
        except UnicodeDecodeError:
            pass
    encoded = base64.b64encode(raw_bytes).decode("ascii")
    marked_ct = content_type if ";base64" in ct_lower else f"{content_type};base64"
    return encoded, marked_ct


def decode_raw_payload(raw_content: str, content_type: str) -> bytes:
    """Reconstruct exact original bytes from a stored RawPayload."""
    if ";base64" in content_type.lower():
        return base64.b64decode(raw_content.encode("ascii"))
    return raw_content.encode("utf-8")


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
        changed = False
        if existing.source_type != source_type:
            existing.source_type = source_type
            changed = True
        if existing.licensing_status != licensing_status:
            existing.licensing_status = licensing_status
            changed = True
        if existing.terms_reference != terms_reference:
            existing.terms_reference = terms_reference
            changed = True
        if changed:
            db.flush()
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
    """Parse an NSE INDAS / NBFC_INDAS / BANKING XBRL XML using structural context discovery."""
    root = ET.fromstring(xml_bytes)

    @dataclass(frozen=True)
    class _CtxMeta:
        start_date: date | None
        end_date: date | None
        instant_date: date | None
        has_dimensions: bool

    contexts: dict[str, _CtxMeta] = {}
    for el in root.iter():
        if el.tag.split("}")[-1] != "context":
            continue
        cid = el.attrib.get("id", "")
        if not cid:
            continue
        sd_txt: str | None = None
        ed_txt: str | None = None
        inst_txt: str | None = None
        has_dims = False
        for ch in el.iter():
            ln = ch.tag.split("}")[-1]
            if ln == "startDate" and ch.text:
                sd_txt = ch.text.strip()
            elif ln == "endDate" and ch.text:
                ed_txt = ch.text.strip()
            elif ln == "instant" and ch.text:
                inst_txt = ch.text.strip()
            elif ln in {"explicitMember", "typedMember"}:
                has_dims = True
        contexts[cid] = _CtxMeta(
            start_date=date.fromisoformat(sd_txt) if sd_txt else None,
            end_date=date.fromisoformat(ed_txt) if ed_txt else None,
            instant_date=date.fromisoformat(inst_txt) if inst_txt else None,
            has_dimensions=has_dims,
        )

    # Collect facts only for known non-dimensional contexts (primary financial statements)
    by_ctx: dict[str, dict[str, tuple[str, str | None]]] = {}
    for el in root:
        ctx_ref = el.attrib.get("contextRef")
        if not ctx_ref or not el.text or not el.text.strip():
            continue
        cmeta = contexts.get(ctx_ref)
        if cmeta is None or cmeta.has_dimensions:
            continue
        tag = el.tag.split("}")[-1]
        by_ctx.setdefault(ctx_ref, {})[tag] = (el.text.strip(), el.attrib.get("unitRef"))

    # Determine reporting basis & publication date from non-dimensional global tags
    found_bases: set[str] = set()
    pub_dt = fallback_published_at
    currency = "INR"
    for tags_map in by_ctx.values():
        if "NatureOfReportStandaloneConsolidated" in tags_map:
            raw_b = tags_map["NatureOfReportStandaloneConsolidated"][0].strip().lower()
            if raw_b == "consolidated":
                found_bases.add("consolidated")
            elif raw_b in {"standalone", "non-consolidated"}:
                found_bases.add("standalone")
            elif raw_b:
                found_bases.add(f"unknown:{raw_b}")
        if "DateOfBoardMeetingWhenFinancialResultsWereApproved" in tags_map and pub_dt is None:
            pub_dt = _parse_nse_datetime(
                tags_map["DateOfBoardMeetingWhenFinancialResultsWereApproved"][0]
            )
        if "DescriptionOfPresentationCurrency" in tags_map:
            cur_val = tags_map["DescriptionOfPresentationCurrency"][0].strip().upper()
            if len(cur_val) == 3:
                currency = cur_val

    if len(found_bases) > 1:
        raise ValueError(f"Ambiguous reporting basis in XBRL filing: {sorted(found_bases)}")
    if len(found_bases) == 1:
        only_basis = next(iter(found_bases))
        if only_basis not in {"standalone", "consolidated"}:
            raise ValueError(f"Unsupported reporting basis in XBRL filing: {only_basis}")
        basis = only_basis
    elif fallback_basis in {"standalone", "consolidated"}:
        basis = fallback_basis
    else:
        raise ValueError(
            "Unknown reporting basis in XBRL filing; refusing to default to standalone."
        )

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

    # Merge non-dimensional instant contexts by instant_date
    instant_tags_by_date: dict[date, dict[str, tuple[str, str | None]]] = {}
    for ctx_ref, tags_map in by_ctx.items():
        cmeta = contexts[ctx_ref]
        if cmeta.instant_date is None:
            continue
        merged = instant_tags_by_date.setdefault(cmeta.instant_date, {})
        for tag, val_tuple in tags_map.items():
            merged.setdefault(tag, val_tuple)

    bs_by_date: dict[date, list[ExtractedLineItem]] = {}
    for inst_dt, tags_map in instant_tags_by_date.items():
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

    # Group non-dimensional duration contexts structurally by (p_start, p_end, freq)
    duration_groups: dict[tuple[date, date, str], dict[str, tuple[str, str | None]]] = {}
    unmatched_durations: list[str] = []
    for ctx_ref, tags_map in by_ctx.items():
        cmeta = contexts[ctx_ref]
        if cmeta.instant_date is not None:
            continue
        sd_txt = tags_map.get("DateOfStartOfReportingPeriod", (None, None))[0]
        ed_txt = tags_map.get("DateOfEndOfReportingPeriod", (None, None))[0]
        try:
            p_start = date.fromisoformat(sd_txt) if sd_txt else cmeta.start_date
            p_end = date.fromisoformat(ed_txt) if ed_txt else cmeta.end_date
        except ValueError:
            unmatched_durations.append(f"invalid_dates:{ctx_ref}")
            continue
        if p_start is None or p_end is None or p_end < p_start:
            unmatched_durations.append(f"incomplete_period:{ctx_ref}")
            continue

        days = (p_end - p_start).days + 1
        if 350 <= days <= 380:
            freq = "annual"
        elif 170 <= days <= 195:
            freq = "half_yearly"
        elif 80 <= days <= 105:
            freq = "quarterly"
        else:
            unmatched_durations.append(f"unsupported_duration_days:{days}:{ctx_ref}")
            continue

        grp = duration_groups.setdefault((p_start, p_end, freq), {})
        for tag, val_tuple in tags_map.items():
            grp.setdefault(tag, val_tuple)

    periods: list[ExtractedPeriod] = []
    for (p_start, p_end, freq), tags_map in sorted(
        duration_groups.items(), key=lambda kv: (kv[0][1], kv[0][2])
    ):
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
                    warnings=list(unmatched_durations),
                )
            )
    return periods


def parse_sec_edgar_companyfacts(
    json_bytes: bytes,
    *,
    cik: str,
    target_years: set[int] | None = None,
) -> list[ExtractedPeriod]:
    """Extract annual 20-F consolidated INR, EPS, and share facts across SEC taxonomies."""
    payload = json.loads(json_bytes.decode("utf-8"))
    facts_by_tax: dict[str, dict[str, Any]] = payload.get("facts", {})
    if not facts_by_tax:
        return []

    # (stmt_type, metric_key, [(taxonomy, concept_name), ...], unit_key, is_instant)
    concept_map: list[tuple[str, str, list[tuple[str, str]], str, bool]] = [
        (
            "income_statement",
            "total_income",
            [("us-gaap", "Revenues"), ("ifrs-full", "Revenue")],
            "INR",
            False,
        ),
        (
            "income_statement",
            "net_interest_income",
            [("us-gaap", "InterestIncomeExpenseNet"), ("ifrs-full", "NetInterestIncome")],
            "INR",
            False,
        ),
        (
            "income_statement",
            "profit_after_tax",
            [("us-gaap", "NetIncomeLoss"), ("ifrs-full", "ProfitLoss")],
            "INR",
            False,
        ),
        (
            "income_statement",
            "eps",
            [
                ("us-gaap", "EarningsPerShareDiluted"),
                ("ifrs-full", "DilutedEarningsLossPerShare"),
                ("ifrs-full", "BasicAndDilutedEarningsLossPerShare"),
            ],
            "INR/shares",
            False,
        ),
        (
            "income_statement",
            "weighted_average_diluted_shares",
            [
                ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding"),
                ("ifrs-full", "DilutedWeightedAverageShares"),
            ],
            "shares",
            False,
        ),
        (
            "balance_sheet",
            "total_assets",
            [("us-gaap", "Assets"), ("ifrs-full", "Assets")],
            "INR",
            True,
        ),
        (
            "balance_sheet",
            "total_liabilities",
            [("us-gaap", "Liabilities"), ("ifrs-full", "Liabilities")],
            "INR",
            True,
        ),
        (
            "balance_sheet",
            "total_equity",
            [("us-gaap", "StockholdersEquity"), ("ifrs-full", "Equity")],
            "INR",
            True,
        ),
        (
            "cash_flow",
            "operating_cash_flow",
            [
                ("us-gaap", "NetCashProvidedByUsedInOperatingActivities"),
                ("ifrs-full", "CashFlowsFromUsedInOperatingActivities"),
            ],
            "INR",
            False,
        ),
        (
            "cash_flow",
            "investing_cash_flow",
            [
                ("us-gaap", "NetCashProvidedByUsedInInvestingActivities"),
                ("ifrs-full", "CashFlowsFromUsedInInvestingActivities"),
            ],
            "INR",
            False,
        ),
        (
            "cash_flow",
            "financing_cash_flow",
            [
                ("us-gaap", "NetCashProvidedByUsedInFinancingActivities"),
                ("ifrs-full", "CashFlowsFromUsedInFinancingActivities"),
            ],
            "INR",
            False,
        ),
    ]

    periods_by_end: dict[date, ExtractedPeriod] = {}
    for stmt_type, metric_key, tax_concepts, unit_key, is_instant in concept_map:
        for tax_name, cname in tax_concepts:
            tax_dict = facts_by_tax.get(tax_name, {})
            cobj = tax_dict.get(cname, {})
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
                if start_str and not is_instant:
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
                        ExtractedLineItem(
                            stmt_type, metric_key, f"{tax_name}:{cname}", norm_val, norm_unit
                        )
                    )
    return list(periods_by_end.values())


_MONTH_MAP = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}


def _extract_header_dates(line: str) -> list[date]:
    """Extract ordered period-end dates from a financial statement table header line."""
    dates: list[date] = []
    # Match e.g. '31st March 2025', '31 March, 2025', 'March 31, 2025', '2025-03-31', '31.03.2025'
    pat = re.compile(
        r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)[,\s]+(\d{4})"
        r"|([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?[,\s]+(\d{4})"
        r"|(\d{4})-(\d{2})-(\d{2})"
        r"|(\d{2})[./-](\d{2})[./-](\d{4})",
        re.IGNORECASE,
    )
    for m in pat.finditer(line):
        try:
            if m.group(1):
                d, mon, y = int(m.group(1)), _MONTH_MAP.get(m.group(2).lower()), int(m.group(3))
            elif m.group(4):
                mon, d, y = _MONTH_MAP.get(m.group(4).lower()), int(m.group(5)), int(m.group(6))
            elif m.group(7):
                y, mon, d = int(m.group(7)), int(m.group(8)), int(m.group(9))
            else:
                d, mon, y = int(m.group(10)), int(m.group(11)), int(m.group(12))
            if mon is not None:
                dates.append(date(y, mon, d))
        except ValueError:
            continue
    return dates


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
    """Extract column-aligned financial statement items from an official IR PDF."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages = reader.pages[:max_pages] if max_pages else reader.pages

    label_paren = r"(?:\s*\([^)]*[A-Za-z][^)]*\))*"
    patterns: list[tuple[str, str, str]] = [
        (
            "income_statement",
            "revenue_from_operations",
            r"^(?:I\.\s*)?Revenue\s+from\s+operations\b",
        ),
        ("income_statement", "other_income", r"^(?:II\.\s*)?Other\s+income\b"),
        ("income_statement", "total_income", rf"^(?:III\.\s*)?Total\s+income{label_paren}"),
        ("income_statement", "total_expenses", rf"^(?:IV\.\s*)?Total\s+expenses{label_paren}"),
        (
            "income_statement",
            "profit_before_tax",
            rf"^(?:(?:VII|V)\.\s*)?Profit\s+before\s+tax{label_paren}",
        ),
        (
            "income_statement",
            "profit_after_tax",
            rf"^(?:(?:IX|XIII)\.\s*)?Profit\s+(?:for\s+the\s+(?:year|period)|after\s+tax)"
            rf"(?:\s+from\s+continuing\s+operations)?{label_paren}",
        ),
        ("balance_sheet", "total_assets", r"^Total\s+assets\b"),
        ("balance_sheet", "total_equity", r"^Total\s+equity\b"),
        ("balance_sheet", "total_liabilities", r"^Total\s+liabilities\b"),
        (
            "cash_flow",
            "operating_cash_flow",
            rf"^Net\s+cash\s+(?:flow/?\(used\)|generated\s+from|used\s+in)\s+"
            rf"(?:in\s+)?operating\s+activities{label_paren}",
        ),
    ]

    val_tok_pat = re.compile(r"\(\s*\d[\d,]*(?:\.\d+)?\s*\)|-?\d[\d,]*(?:\.\d+)?|--?")
    items_by_key: dict[tuple[str, str], ExtractedLineItem] = {}
    warnings: list[str] = []

    for page_idx, page in enumerate(pages, start=1):
        page_text = page.extract_text() or ""
        if not page_text.strip():
            continue

        divisor = Decimal("1")
        if re.search(r"(₹|rs\.?|inr|amounts)\s*in\s*millions?", page_text, re.I):
            divisor = MILLION_TO_CRORE
        elif re.search(r"(₹|rs\.?|inr|amounts)\s*in\s*lakhs?", page_text, re.I):
            divisor = Decimal("100")

        lines = [ln.strip() for ln in page_text.splitlines() if ln.strip()]
        col_dates: list[date] = []
        col_idx: int | None = None

        for ln in lines:
            hdr_dates = _extract_header_dates(ln)
            if hdr_dates and (
                "particulars" in ln.lower()
                or "as at" in ln.lower()
                or "year ended" in ln.lower()
                or len(hdr_dates) >= 2
            ):
                col_dates = hdr_dates
                col_idx = hdr_dates.index(period_end) if period_end in hdr_dates else None
                continue

            if not col_dates or col_idx is None:
                continue

            for stmt_type, metric_key, label_pat in patterns:
                if (stmt_type, metric_key) in items_by_key:
                    continue
                m = re.match(label_pat, ln, re.IGNORECASE)
                if not m:
                    continue
                rest = ln[m.end() :].strip()
                if len(re.findall(r"[A-Za-z]{2,}", rest)) >= 2:
                    continue
                tokens = val_tok_pat.findall(rest)
                if len(tokens) < len(col_dates):
                    continue
                # Take the trailing K column tokens so any Note number before them is ignored
                col_tokens = tokens[-len(col_dates) :]
                raw_tok = col_tokens[col_idx]
                raw_val = _parse_decimal(raw_tok)
                if raw_val is None:
                    continue
                norm_val = (raw_val / divisor).quantize(Decimal("0.0001"))
                items_by_key[(stmt_type, metric_key)] = ExtractedLineItem(
                    stmt_type, metric_key, m.group(0).strip(), norm_val, "crores"
                )

        if not col_dates:
            if any(re.match(lp, ln, re.I) for ln in lines for _, _, lp in patterns):
                warnings.append(f"page_{page_idx}:missing_or_unparseable_column_header")
        elif col_idx is None:
            warnings.append(f"page_{page_idx}:target_period_end_not_in_header")

    return ExtractedPeriod(
        period_start=period_start,
        period_end=period_end,
        fiscal_year=_fiscal_year_label(period_end),
        reporting_frequency=reporting_frequency,
        reporting_basis=reporting_basis,
        published_at=published_at,
        currency="INR",
        filing_reference=filing_reference,
        items=list(items_by_key.values()),
        warnings=warnings,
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
    raw_text, stored_content_type = encode_raw_payload(raw_bytes, content_type)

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
        content_type=stored_content_type,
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
    authorized: bool = False,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Discover, download, parse, and ingest NSE XBRL filings only when explicitly authorized."""
    if not authorized:
        raise PermissionError(
            "Automated NSE XBRL collection is disabled because NSE source licensing_status "
            "is 'restricted' without documented authorization. Supply an official local XBRL "
            "file via import_local_xbrl_filing() or pass authorized=True only with permission."
        )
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
        source_type="REGULATORY_FILING",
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


def register_company_ir_source(
    db: Session,
    *,
    provider_name: str = IR_PDF_SOURCE_NAME,
    reference_url: str = "",
    licensing_status: str = "unknown",
    terms_reference: str = (
        "Issuer investor-relations publication; verify issuer terms before redistribution."
    ),
    description: str = "Analyst-supplied or issuer-published investor relations financial PDF.",
) -> DataSource:
    """Register or update an issuer IR document source under COMPANY_FILING."""
    return _get_or_create_source(
        db,
        provider_name=provider_name,
        source_type="COMPANY_FILING",
        licensing_status=licensing_status,
        reference_url=reference_url,
        terms_reference=terms_reference,
        description=description,
    )


def import_local_xbrl_filing(
    db: Session,
    *,
    symbol: str,
    file_path: Path,
    source_reference: str,
    source_type: str = "EXCHANGE_FILING",
    licensing_status: str = "restricted",
    fallback_basis: str | None = None,
    fallback_published_at: datetime | None = None,
    run_analytics: bool = True,
) -> dict[str, Any]:
    """Import an analyst-supplied local XBRL XML filing with full checksum provenance."""
    sec = db.scalars(
        select(Security).where(Security.exchange == "NSE", Security.symbol == symbol)
    ).first()
    if sec is None:
        raise ValueError(f"NSE security '{symbol}' not found.")
    company = db.get(Company, sec.company_id)
    assert company is not None

    xml_bytes = file_path.read_bytes()
    periods = parse_nse_xbrl_document(
        xml_bytes,
        filing_reference=source_reference,
        fallback_basis=fallback_basis,
        fallback_published_at=fallback_published_at,
    )
    if not periods:
        raise ValueError(f"No valid reporting periods extracted from '{file_path}'.")

    source = _get_or_create_source(
        db,
        provider_name=NSE_XBRL_SOURCE_NAME,
        source_type=source_type,
        licensing_status=licensing_status,
        reference_url=(
            "https://www.nseindia.com/companies-listing/corporate-filings-financial-results"
        ),
        terms_reference=(
            "Analyst-supplied official XBRL filing; redistribution restricted without license."
        ),
        description="Official NSE corporate financial results and integrated XBRL filings.",
    )
    res = ingest_extracted_periods(
        db,
        company=company,
        security=sec,
        source=source,
        raw_bytes=xml_bytes,
        content_type="application/xml",
        source_reference=source_reference,
        transformation_id="nse_xbrl.local_import.v1",
        periods=periods,
        run_analytics=run_analytics,
    )
    return {
        "symbol": symbol,
        "source_reference": source_reference,
        "payload_checksum": _compute_sha256_bytes(xml_bytes),
        "periods_parsed": len(periods),
        **res,
    }
