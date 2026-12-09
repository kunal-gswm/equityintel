"""Idempotent acquisition and ingestion of verified pilot data for IREDA and INFY (T22).

All persistence goes strictly through EQUITYINTEL's existing T05-T10 services:
- app.securities.service
- app.provenance.service
- app.market_data.service
- app.corporate_actions.service
- app.financials.service
- app.quality.service
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
from datetime import UTC, date, datetime
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.corporate_actions import service as ca_service
from app.corporate_actions.models import CorporateAction
from app.corporate_actions.schemas import CorporateActionCreate
from app.db import Base, create_db_engine, create_session_factory
from app.financials import service as fin_service
from app.financials.models import FinancialPeriod
from app.financials.schemas import (
    FinancialLineItemBatchCreate,
    FinancialLineItemCreate,
    FinancialPeriodCreate,
)
from app.market_data import service as md_service
from app.market_data.schemas import MarketDataIngestRequest
from app.provenance import service as prov_service
from app.provenance.models import DataSource
from app.provenance.schemas import (
    DataSourceCreate,
    NormalizedRecordCreate,
    RawPayloadCreate,
    SourceRetrievalCreate,
)
from app.quality import service as quality_service
from app.securities import service as sec_service
from app.securities.models import Company, Security
from app.securities.schemas import CompanyCreate, SecurityCreate

RAW_DIR = Path(__file__).resolve().parents[1] / "data" / "pilot_raw"
TEJHQ_DATASET_URL = "https://huggingface.co/datasets/tejhq/indian-markets"
INFY_6K_URL = "https://www.sec.gov/Archives/edgar/data/1067491/000106749125000008/exv99w03.htm"
IREDA_RESULTS_URL = "https://ireda.in/financial-results"


class _HtmlTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_td = False
        self.tables: list[list[list[str]]] = []
        self._cur_table: list[list[str]] = []
        self._cur_row: list[str] = []
        self._cur_cell: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._cur_table = []
        elif tag == "tr":
            self._cur_row = []
        elif tag in ("td", "th"):
            self._in_td = True
            self._cur_cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._in_td:
            self._in_td = False
            text = re.sub(r"\s+", " ", "".join(self._cur_cell)).strip()
            self._cur_row.append(text)
        elif tag == "tr":
            if any(c for c in self._cur_row):
                self._cur_table.append(self._cur_row)
        elif tag == "table":
            if self._cur_table:
                self.tables.append(self._cur_table)

    def handle_data(self, data: str) -> None:
        if self._in_td:
            self._cur_cell.append(data)


def _get_with_retry(url: str, **kwargs: Any) -> httpx.Response:
    for attempt in range(4):
        try:
            resp = httpx.get(url, **kwargs)
            if resp.status_code >= 500 or resp.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp
        except httpx.RequestError:
            if attempt == 3:
                raise
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch {url}")


def ensure_raw_files(raw_dir: Path = RAW_DIR) -> dict[str, Path]:
    """Download raw pilot files into raw_dir if not already cached locally."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    for sym in ("IREDA", "INFY"):
        target = raw_dir / f"tejhq_nse_{sym}.json"
        if not target.exists():
            all_rows: list[dict[str, Any]] = []
            offset = 0
            where_clause = f'"symbol"=\'{sym}\' AND "year">=2024'
            while True:
                resp = _get_with_retry(
                    "https://datasets-server.huggingface.co/filter",
                    params={
                        "dataset": "tejhq/indian-markets",
                        "config": "nse",
                        "split": "train",
                        "where": where_clause,
                        "offset": offset,
                        "length": 100,
                    },
                    timeout=30,
                )
                data = resp.json()
                rows = [x["row"] for x in data.get("rows", [])]
                if not rows:
                    break
                all_rows.extend(rows)
                offset += len(rows)
                if offset >= data.get("num_rows_total", 0):
                    break
                time.sleep(0.2)
            target.write_text(json.dumps(all_rows, indent=2), encoding="utf-8")
        paths[f"nse_{sym}"] = target

    infy_htm = raw_dir / "infy_indas_fy25_exv99w03.htm"
    if not infy_htm.exists():
        resp = _get_with_retry(
            INFY_6K_URL,
            headers={"User-Agent": "EQUITYINTEL pilot-validation@example.com"},
            timeout=30,
        )
        infy_htm.write_bytes(resp.content)
    paths["infy_filing"] = infy_htm
    return paths


def _get_or_create_source(db: Session, payload: DataSourceCreate) -> DataSource:
    existing = db.scalars(
        select(DataSource).where(DataSource.provider_name == payload.provider_name)
    ).first()
    if existing is not None:
        return existing
    return prov_service.create_data_source(db, payload)


def _get_or_create_company_and_security(
    db: Session,
    *,
    company_payload: CompanyCreate,
    security_payload_fn: Any,
) -> tuple[Company, Security]:
    company = db.scalars(select(Company).where(Company.cin == company_payload.cin)).first()
    if company is None:
        company = sec_service.create_company(db, company_payload)

    sec_payload: SecurityCreate = security_payload_fn(company.id)
    security = db.scalars(
        select(Security).where(
            Security.exchange == sec_payload.exchange,
            Security.symbol == sec_payload.symbol,
        )
    ).first()
    if security is None:
        security = sec_service.create_security(db, sec_payload)
    return company, security


def _rows_to_nse_csv(rows: list[dict[str, Any]]) -> tuple[str, date, date]:
    sorted_rows = sorted(rows, key=lambda r: r["date"])
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["SYMBOL", "SERIES", "OPEN", "HIGH", "LOW", "CLOSE", "TOTTRDQTY", "TIMESTAMP"])
    for r in sorted_rows:
        writer.writerow(
            [
                r["symbol"],
                r["series"],
                r["open"],
                r["high"],
                r["low"],
                r["close"],
                r["volume"],
                r["date"],
            ]
        )
    start_d = date.fromisoformat(sorted_rows[0]["date"])
    end_d = date.fromisoformat(sorted_rows[-1]["date"])
    return buf.getvalue(), start_d, end_d


def _parse_infy_indas_html(html_text: str) -> dict[str, dict[str, Decimal]]:
    """Extract verified FY25 & FY24 Consolidated Ind AS figures (INR Crore) from exv99w03.htm."""
    parser = _HtmlTableParser()
    parser.feed(html_text)
    t_pnl, t_bs, t_cf = parser.tables[1], parser.tables[7], parser.tables[8]

    def _clean_num(raw: str) -> Decimal:
        s = raw.replace(",", "").strip()
        if s.startswith("(") and s.endswith(")"):
            s = "-" + s[1:-1]
        return Decimal(s)

    def _extract_2col(
        table: list[list[str]], label: str, col_fy25: int, col_fy24: int
    ) -> tuple[Decimal, Decimal]:
        for row in table:
            cells = [c for c in row if c]
            if cells and cells[0].startswith(label):
                return _clean_num(cells[col_fy25]), _clean_num(cells[col_fy24])
        raise ValueError(f"Label not found in Infosys HTML table: {label}")

    rev_25, rev_24 = _extract_2col(t_pnl, "Revenue from operations", -2, -1)
    oth_25, oth_24 = _extract_2col(t_pnl, "Other income, net", -2, -1)
    tot_inc_25, tot_inc_24 = _extract_2col(t_pnl, "Total Income", -2, -1)
    fin_cost_25, fin_cost_24 = _extract_2col(t_pnl, "Finance cost", -2, -1)
    tot_exp_25, tot_exp_24 = _extract_2col(t_pnl, "Total expenses", -2, -1)
    pbt_25, pbt_24 = _extract_2col(t_pnl, "Profit before tax", -2, -1)
    pat_25, pat_24 = _extract_2col(t_pnl, "Profit for the period", -2, -1)
    eps_b_25, eps_b_24 = _extract_2col(t_pnl, "Basic (in", -2, -1)
    eps_d_25, eps_d_24 = _extract_2col(t_pnl, "Diluted (in", -2, -1)

    ebit_25 = tot_inc_25 - oth_25 - (tot_exp_25 - fin_cost_25)
    ebit_24 = tot_inc_24 - oth_24 - (tot_exp_24 - fin_cost_24)

    ca_25, ca_24 = _extract_2col(t_bs, "Total current assets", -2, -1)
    cash_25, cash_24 = _extract_2col(t_bs, "Cash and cash equivalents", -2, -1)
    ta_25, ta_24 = _extract_2col(t_bs, "Total Assets", -2, -1)
    eq_25, eq_24 = _extract_2col(t_bs, "Total equity", -2, -1)
    cl_25, cl_24 = _extract_2col(t_bs, "Total current liabilities", -2, -1)
    tel_25, tel_24 = _extract_2col(t_bs, "Total equity and liabilities", -2, -1)
    lease_nc_25, lease_nc_24 = _extract_2col(t_bs, "Lease liabilities", -2, -1)

    ocf_25, ocf_24 = _extract_2col(t_cf, "Net cash generated by operating activities", -2, -1)
    capex_raw_25, capex_raw_24 = _extract_2col(
        t_cf, "Expenditure on property, plant and equipment and intangibles", -2, -1
    )
    icf_25, icf_24 = _extract_2col(t_cf, "Net cash used in investing activities", -2, -1)
    fcf_25, fcf_24 = _extract_2col(t_cf, "Net cash used in financing activities", -2, -1)
    net_cf_25, net_cf_24 = _extract_2col(
        t_cf, "Net increase / (decrease) in cash and cash equivalents", -2, -1
    )

    return {
        "FY25": {
            "revenue_from_operations": rev_25,
            "other_income": oth_25,
            "total_income": tot_inc_25,
            "total_expenses": tot_exp_25,
            "finance_cost": fin_cost_25,
            "ebit": ebit_25,
            "profit_before_tax": pbt_25,
            "profit_after_tax": pat_25,
            "basic_eps": eps_b_25,
            "diluted_eps": eps_d_25,
            "current_assets": ca_25,
            "cash_and_equivalents": cash_25,
            "total_assets": ta_25,
            "total_equity": eq_25,
            "current_liabilities": cl_25,
            "total_equity_and_liabilities": tel_25,
            "total_debt": lease_nc_25,
            "operating_cash_flow": ocf_25,
            "investing_cash_flow": icf_25,
            "financing_cash_flow": fcf_25,
            "net_change_in_cash": net_cf_25,
            "capital_expenditure": abs(capex_raw_25),
        },
        "FY24": {
            "revenue_from_operations": rev_24,
            "other_income": oth_24,
            "total_income": tot_inc_24,
            "total_expenses": tot_exp_24,
            "finance_cost": fin_cost_24,
            "ebit": ebit_24,
            "profit_before_tax": pbt_24,
            "profit_after_tax": pat_24,
            "basic_eps": eps_b_24,
            "diluted_eps": eps_d_24,
            "current_assets": ca_24,
            "cash_and_equivalents": cash_24,
            "total_assets": ta_24,
            "total_equity": eq_24,
            "current_liabilities": cl_24,
            "total_equity_and_liabilities": tel_24,
            "total_debt": lease_nc_24,
            "operating_cash_flow": ocf_24,
            "investing_cash_flow": icf_24,
            "financing_cash_flow": fcf_24,
            "net_change_in_cash": net_cf_24,
            "capital_expenditure": abs(capex_raw_24),
        },
    }


def _ingest_period_if_absent(
    db: Session,
    *,
    company_id: UUID,
    data_source_id: UUID,
    period_start: date,
    period_end: date,
    fiscal_year: str,
    reporting_frequency: str,
    reporting_basis: str,
    published_at: datetime,
    filing_reference: str,
    raw_content: str,
    line_items: list[FinancialLineItemCreate],
) -> tuple[FinancialPeriod, bool]:
    existing = db.scalars(
        select(FinancialPeriod).where(
            FinancialPeriod.company_id == company_id,
            FinancialPeriod.period_end == period_end,
            FinancialPeriod.reporting_frequency == reporting_frequency,
            FinancialPeriod.reporting_basis == reporting_basis,
        )
    ).first()
    if existing is not None:
        return existing, False

    ret = prov_service.record_retrieval(
        db,
        SourceRetrievalCreate(
            data_source_id=data_source_id,
            retrieval_status="succeeded",
            source_url=filing_reference,
            published_at=published_at,
            raw_payload=RawPayloadCreate(
                content_type="application/json",
                raw_content=raw_content,
            ),
        ),
    )
    norm = prov_service.create_normalized_record(
        db,
        NormalizedRecordCreate(
            data_source_id=data_source_id,
            retrieval_id=ret.id,
            raw_payload_id=ret.raw_payload_id,
            record_domain="financial_statement",
            transformation_id="pilot_verified_extract.v1",
            normalization_status="normalized",
            normalized_data_json={
                "company_id": str(company_id),
                "fiscal_year": fiscal_year,
                "period_end": period_end.isoformat(),
                "reporting_basis": reporting_basis,
            },
        ),
    )
    period = fin_service.create_financial_period(
        db,
        FinancialPeriodCreate(
            company_id=company_id,
            period_start=period_start,
            period_end=period_end,
            fiscal_year=fiscal_year,
            reporting_frequency=reporting_frequency,
            reporting_basis=reporting_basis,
            published_at=published_at,
            currency="INR",
            filing_reference=filing_reference,
            data_source_id=data_source_id,
            retrieval_id=ret.id,
            normalized_record_id=norm.id,
        ),
    )
    fin_service.add_line_items(
        db,
        period.id,
        FinancialLineItemBatchCreate(items=line_items),
    )
    quality_service.validate_financial_period(db, period.id)
    return period, True


def _register_dividend_if_absent(
    db: Session,
    *,
    security_id: UUID,
    data_source_id: UUID,
    ex_date: date,
    cash_amount: Decimal,
    source_reference: str,
    notes: str,
) -> bool:
    existing = db.scalars(
        select(CorporateAction).where(
            CorporateAction.security_id == security_id,
            CorporateAction.action_type == "DIVIDEND",
            CorporateAction.ex_date == ex_date,
        )
    ).first()
    if existing is not None:
        return False
    ca_service.register_corporate_action(
        db,
        CorporateActionCreate(
            security_id=security_id,
            data_source_id=data_source_id,
            action_type="DIVIDEND",
            ex_date=ex_date,
            record_date=ex_date,
            cash_amount=cash_amount,
            currency="INR",
            verification_status="verified",
            source_reference=source_reference,
            notes=notes,
        ),
    )
    return True


def run_pilot_ingestion(db: Session, raw_dir: Path = RAW_DIR) -> dict[str, Any]:
    """Acquire (if needed) and idempotently ingest IREDA and INFY pilot data."""
    paths = ensure_raw_files(raw_dir)

    tej_source = _get_or_create_source(
        db,
        DataSourceCreate(
            provider_name="TejHQ Indian Markets (NSE Bhavcopy Parquet)",
            source_type="MARKET_DATA",
            base_url=TEJHQ_DATASET_URL,
            licensing_status="permitted",
            expected_freshness_hours=48,
            notes="MIT pipeline (tejhq/tej-bazaar) over public NSE Bhavcopy files.",
        ),
    )
    sec_edgar_source = _get_or_create_source(
        db,
        DataSourceCreate(
            provider_name="SEC EDGAR Form 6-K (Infosys Ind AS Release)",
            source_type="EXCHANGE_FILING",
            base_url="https://data.sec.gov",
            licensing_status="permitted",
            expected_freshness_hours=168,
            notes="Official public SEC EDGAR filing furnishing NSE/BSE Ind AS release.",
        ),
    )
    ireda_filing_source = _get_or_create_source(
        db,
        DataSourceCreate(
            provider_name="IREDA Official Audited Financial Results (Exchange/PIB)",
            source_type="EXCHANGE_FILING",
            base_url=IREDA_RESULTS_URL,
            licensing_status="permitted",
            expected_freshness_hours=168,
            notes="Official IREDA FY25/FY24 audited standalone figures (Board 2025-04-15).",
        ),
    )

    ireda_co, ireda_sec = _get_or_create_company_and_security(
        db,
        company_payload=CompanyCreate(
            legal_name="Indian Renewable Energy Development Agency Limited",
            common_name="IREDA",
            cin="L65100DL1987GOI027265",
            sector="Financial Services",
            industry="NBFC",
            country="IN",
            reporting_currency="INR",
        ),
        security_payload_fn=lambda cid: SecurityCreate(
            company_id=cid,
            exchange="NSE",
            symbol="IREDA",
            series="EQ",
            isin="INE202E01016",
            security_type="EQUITY",
            listing_status="ACTIVE",
            is_primary_listing=True,
        ),
    )

    infy_co, infy_sec = _get_or_create_company_and_security(
        db,
        company_payload=CompanyCreate(
            legal_name="Infosys Limited",
            common_name="Infosys",
            cin="L85110KA1981PLC013115",
            sector="Information Technology",
            industry="IT Services",
            country="IN",
            reporting_currency="INR",
        ),
        security_payload_fn=lambda cid: SecurityCreate(
            company_id=cid,
            exchange="NSE",
            symbol="INFY",
            series="EQ",
            isin="INE009A01021",
            security_type="EQUITY",
            listing_status="ACTIVE",
            is_primary_listing=True,
        ),
    )

    # Market data ingestion
    ireda_rows = json.loads(paths["nse_IREDA"].read_text(encoding="utf-8"))
    ireda_csv, ireda_s, ireda_e = _rows_to_nse_csv(ireda_rows)
    ireda_md = md_service.ingest_daily_ohlcv(
        db,
        MarketDataIngestRequest(
            security_id=ireda_sec.id,
            data_source_id=tej_source.id,
            start_date=ireda_s,
            end_date=ireda_e,
            raw_csv=ireda_csv,
            source_reference=f"{TEJHQ_DATASET_URL}#nse/IREDA",
            published_at=datetime.combine(ireda_e, datetime.min.time(), tzinfo=UTC),
        ),
    )

    infy_rows = json.loads(paths["nse_INFY"].read_text(encoding="utf-8"))
    infy_csv, infy_s, infy_e = _rows_to_nse_csv(infy_rows)
    infy_md = md_service.ingest_daily_ohlcv(
        db,
        MarketDataIngestRequest(
            security_id=infy_sec.id,
            data_source_id=tej_source.id,
            start_date=infy_s,
            end_date=infy_e,
            raw_csv=infy_csv,
            source_reference=f"{TEJHQ_DATASET_URL}#nse/INFY",
            published_at=datetime.combine(infy_e, datetime.min.time(), tzinfo=UTC),
        ),
    )

    # Infosys Dividends (2024-2025)
    # Note: corporate_actions enforces unique (security_id, ex_date, action_type), so on
    # 2024-05-31 (Final INR 20.00 + Special INR 8.00), only one DIVIDEND row can be stored.
    infy_divs_added = 0
    for ex_d, amt, note in [
        (
            date(2024, 5, 31),
            Decimal("20.00"),
            "FY24 Final Dividend (Special INR 8.00 also on same ex_date)",
        ),
        (date(2024, 10, 29), Decimal("21.00"), "FY25 Interim Dividend"),
        (date(2025, 5, 30), Decimal("22.00"), "FY25 Final Dividend"),
        (date(2025, 10, 27), Decimal("23.00"), "FY26 Interim Dividend"),
    ]:
        if _register_dividend_if_absent(
            db,
            security_id=infy_sec.id,
            data_source_id=sec_edgar_source.id,
            ex_date=ex_d,
            cash_amount=amt,
            source_reference=INFY_6K_URL,
            notes=note,
        ):
            infy_divs_added += 1

    # Infosys Consolidated Ind AS Financial Statements (FY25 & FY24)
    infy_parsed = _parse_infy_indas_html(paths["infy_filing"].read_text(encoding="utf-8"))
    infy_periods_added = 0
    for fy_key, p_start, p_end, fy_label, pub_dt in [
        (
            "FY25",
            date(2024, 4, 1),
            date(2025, 3, 31),
            "2024-25",
            datetime(2025, 4, 17, 12, 0, tzinfo=UTC),
        ),
        (
            "FY24",
            date(2023, 4, 1),
            date(2024, 3, 31),
            "2023-24",
            datetime(2024, 4, 18, 12, 0, tzinfo=UTC),
        ),
    ]:
        m = infy_parsed[fy_key]
        items = [
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="revenue_from_operations",
                original_label="Revenue from operations",
                reported_value=m["revenue_from_operations"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="other_income",
                original_label="Other income, net",
                reported_value=m["other_income"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="total_income",
                original_label="Total Income",
                reported_value=m["total_income"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="total_expenses",
                original_label="Total expenses",
                reported_value=m["total_expenses"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="finance_cost",
                original_label="Finance cost",
                reported_value=m["finance_cost"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="ebit",
                original_label=(
                    "Operating profit (derived from Revenue - Operating Expenses ex finance cost)"
                ),
                reported_value=m["ebit"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="profit_before_tax",
                original_label="Profit before tax",
                reported_value=m["profit_before_tax"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="profit_after_tax",
                original_label="Profit for the period",
                reported_value=m["profit_after_tax"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="basic_eps",
                original_label="Basic EPS (par value 5/-)",
                reported_value=m["basic_eps"],
                unit="per_share",
                original_unit="INR/share",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="diluted_eps",
                original_label="Diluted EPS (par value 5/-)",
                reported_value=m["diluted_eps"],
                unit="per_share",
                original_unit="INR/share",
            ),
            FinancialLineItemCreate(
                statement_type="balance_sheet",
                metric_key="current_assets",
                original_label="Total current assets",
                reported_value=m["current_assets"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="balance_sheet",
                metric_key="cash_and_equivalents",
                original_label="Cash and cash equivalents",
                reported_value=m["cash_and_equivalents"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="balance_sheet",
                metric_key="total_assets",
                original_label="Total Assets",
                reported_value=m["total_assets"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="balance_sheet",
                metric_key="total_equity",
                original_label="Total equity",
                reported_value=m["total_equity"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="balance_sheet",
                metric_key="current_liabilities",
                original_label="Total current liabilities",
                reported_value=m["current_liabilities"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="balance_sheet",
                metric_key="total_equity_and_liabilities",
                original_label="Total equity and liabilities",
                reported_value=m["total_equity_and_liabilities"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="balance_sheet",
                metric_key="total_debt",
                original_label="Non-current lease liabilities",
                reported_value=m["total_debt"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="cash_flow",
                metric_key="operating_cash_flow",
                original_label="Net cash generated by operating activities",
                reported_value=m["operating_cash_flow"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="cash_flow",
                metric_key="investing_cash_flow",
                original_label="Net cash used in investing activities",
                reported_value=m["investing_cash_flow"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="cash_flow",
                metric_key="financing_cash_flow",
                original_label="Net cash used in financing activities",
                reported_value=m["financing_cash_flow"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="cash_flow",
                metric_key="net_change_in_cash",
                original_label="Net increase / (decrease) in cash and cash equivalents",
                reported_value=m["net_change_in_cash"],
                unit="crores",
                original_unit="INR Crore",
            ),
            FinancialLineItemCreate(
                statement_type="cash_flow",
                metric_key="capital_expenditure",
                original_label="Expenditure on property, plant and equipment and intangibles",
                reported_value=m["capital_expenditure"],
                unit="crores",
                original_unit="INR Crore",
            ),
        ]
        _, created = _ingest_period_if_absent(
            db,
            company_id=infy_co.id,
            data_source_id=sec_edgar_source.id,
            period_start=p_start,
            period_end=p_end,
            fiscal_year=fy_label,
            reporting_frequency="annual",
            reporting_basis="consolidated",
            published_at=pub_dt,
            filing_reference=INFY_6K_URL,
            raw_content=json.dumps({k: str(v) for k, v in m.items()}, sort_keys=True),
            line_items=items,
        )
        if created:
            infy_periods_added += 1

    # IREDA Standalone Audited Financial Statements (FY25 & FY24)
    ireda_periods_added = 0
    ireda_fy_specs = [
        (
            date(2024, 4, 1),
            date(2025, 3, 31),
            "2024-25",
            datetime(2025, 4, 15, 12, 0, tzinfo=UTC),
            [
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="revenue_from_operations",
                    original_label="Revenue from operations",
                    reported_value=Decimal("6742"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="finance_cost",
                    original_label="Finance cost",
                    reported_value=Decimal("4141.03"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="profit_before_tax",
                    original_label="Profit before tax",
                    reported_value=Decimal("2104"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="profit_after_tax",
                    original_label="Profit after tax",
                    reported_value=Decimal("1699"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="basic_eps",
                    original_label="Basic EPS",
                    reported_value=Decimal("6.32"),
                    unit="per_share",
                    original_unit="INR/share",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="total_assets",
                    original_label="Total Assets",
                    reported_value=Decimal("79734.35"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="total_equity",
                    original_label="Total Equity / Net Worth",
                    reported_value=Decimal("10266.16"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="total_debt",
                    original_label=(
                        "Total Borrowings (Debt Securities + Borrowings + Subordinated Liabilities)"
                    ),
                    reported_value=Decimal("64740.31"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="cash_and_equivalents",
                    original_label="Cash and cash equivalents",
                    reported_value=Decimal("29.84"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="gross_npa",
                    original_label="Gross NPA (%)",
                    reported_value=Decimal("2.45"),
                    unit="percentage",
                    original_unit="%",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="net_npa",
                    original_label="Net NPA (%)",
                    reported_value=Decimal("1.35"),
                    unit="percentage",
                    original_unit="%",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="capital_adequacy_ratio",
                    original_label="CRAR (%)",
                    reported_value=Decimal("15.51"),
                    unit="percentage",
                    original_unit="%",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="closing_diluted_shares",
                    original_label="Closing equity shares (268.776 crore shares)",
                    reported_value=Decimal("268.776"),
                    unit="crores",
                    original_unit="Crore shares",
                ),
            ],
        ),
        (
            date(2023, 4, 1),
            date(2024, 3, 31),
            "2023-24",
            datetime(2024, 4, 19, 12, 0, tzinfo=UTC),
            [
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="revenue_from_operations",
                    original_label="Revenue from operations",
                    reported_value=Decimal("4948"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="profit_before_tax",
                    original_label="Profit before tax",
                    reported_value=Decimal("1682"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="profit_after_tax",
                    original_label="Profit after tax",
                    reported_value=Decimal("1252"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="total_assets",
                    original_label="Total Assets",
                    reported_value=Decimal("62600.45"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="total_equity",
                    original_label="Total Equity / Net Worth",
                    reported_value=Decimal("8559"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="total_debt",
                    original_label="Total Borrowings",
                    reported_value=Decimal("49686.87"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="cash_and_equivalents",
                    original_label="Cash and cash equivalents",
                    reported_value=Decimal("74.21"),
                    unit="crores",
                    original_unit="INR Crore",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="gross_npa",
                    original_label="Gross NPA (%)",
                    reported_value=Decimal("2.36"),
                    unit="percentage",
                    original_unit="%",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="net_npa",
                    original_label="Net NPA (%)",
                    reported_value=Decimal("0.99"),
                    unit="percentage",
                    original_unit="%",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="capital_adequacy_ratio",
                    original_label="CRAR (%) restated",
                    reported_value=Decimal("17.77"),
                    unit="percentage",
                    original_unit="%",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="closing_diluted_shares",
                    original_label="Closing equity shares (268.776 crore shares)",
                    reported_value=Decimal("268.776"),
                    unit="crores",
                    original_unit="Crore shares",
                ),
            ],
        ),
    ]
    for p_start, p_end, fy_label, pub_dt, items in ireda_fy_specs:
        _, created = _ingest_period_if_absent(
            db,
            company_id=ireda_co.id,
            data_source_id=ireda_filing_source.id,
            period_start=p_start,
            period_end=p_end,
            fiscal_year=fy_label,
            reporting_frequency="annual",
            reporting_basis="standalone",
            published_at=pub_dt,
            filing_reference=IREDA_RESULTS_URL,
            raw_content=json.dumps(
                {i.metric_key: str(i.reported_value) for i in items},
                sort_keys=True,
            ),
            line_items=items,
        )
        if created:
            ireda_periods_added += 1

    return {
        "ireda": {
            "company_id": str(ireda_co.id),
            "security_id": str(ireda_sec.id),
            "market_inserted": ireda_md.inserted_bars,
            "market_skipped": ireda_md.skipped_existing_bars,
            "periods_added": ireda_periods_added,
        },
        "infy": {
            "company_id": str(infy_co.id),
            "security_id": str(infy_sec.id),
            "market_inserted": infy_md.inserted_bars,
            "market_skipped": infy_md.skipped_existing_bars,
            "dividends_added": infy_divs_added,
            "periods_added": infy_periods_added,
        },
    }


def main() -> None:
    db_path = Path(__file__).resolve().parents[1] / "equityintel.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    with session_factory() as db:
        summary = run_pilot_ingestion(db)
        print(json.dumps(summary, indent=2))
    engine.dispose()


if __name__ == "__main__":
    main()
