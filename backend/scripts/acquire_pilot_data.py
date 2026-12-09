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
import hashlib
import io
import json
import re
import time
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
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
from app.provenance.models import DataSource, NormalizedRecord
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
IREDA_PIB_FY25_URL = "https://www.pib.gov.in/PressReleasePage.aspx?PRID=2121943&reg=3&lang=2"
IREDA_PIB_FY24_URL = "https://www.pib.gov.in/PressReleaseIframePage.aspx?PRID=2018321&reg=48&lang=2"
IREDA_AUDITED_PDF_URL = (
    "https://www.ireda.in/IredaWebPortal/documents/investors/financial-results/"
    "audited/2024-25-q4-31-03-2025.pdf"
)

INFY_DIVIDEND_EVENTS: tuple[dict[str, Any], ...] = (
    {
        "ex_date": date(2024, 5, 31),
        "dividend_kind": "final",
        "cash_amount": Decimal("20.00"),
        "filename": "infy_div_2024_05_31.htm",
        "url": ("https://www.sec.gov/Archives/edgar/data/1067491/000106749124000014/exv99w03.htm"),
        "published_at": datetime(2024, 4, 18, 12, 0, tzinfo=UTC),
        "expected_pattern": r"final\s+dividend\s+of\s+[^0-9]{0,5}20",
        "notes": (
            "FY24 Final Dividend INR 20.00/share (SEC 6-K 0001067491-24-000014 exv99w03.htm; "
            "secondary corroboration: tejhq/indian-markets actions aggregate Rs 28 = Special 8 + "
            "Final 20). Special Dividend INR 8.00/share also had record/ex_date 2024-05-31."
        ),
    },
    {
        "ex_date": date(2024, 10, 29),
        "dividend_kind": "interim",
        "cash_amount": Decimal("21.00"),
        "filename": "infy_div_2024_10_29.htm",
        "url": ("https://www.sec.gov/Archives/edgar/data/1067491/000106749124000032/exv99w03.htm"),
        "published_at": datetime(2024, 10, 17, 12, 0, tzinfo=UTC),
        "expected_pattern": r"interim\s+dividend\s+of\s+[^0-9]{0,5}21",
        "notes": (
            "FY25 Interim Dividend INR 21.00/share (SEC 6-K 0001067491-24-000032 exv99w03.htm; "
            "secondary corroboration: tejhq/indian-markets actions)."
        ),
    },
    {
        "ex_date": date(2025, 5, 30),
        "dividend_kind": "final",
        "cash_amount": Decimal("22.00"),
        "filename": "infy_div_2025_05_30.htm",
        "url": ("https://www.sec.gov/Archives/edgar/data/1067491/000106749125000008/exv99w03.htm"),
        "published_at": datetime(2025, 4, 17, 12, 0, tzinfo=UTC),
        "expected_pattern": r"final\s+dividend\s+of\s+[^0-9]{0,5}22",
        "notes": (
            "FY25 Final Dividend INR 22.00/share (SEC 6-K 0001067491-25-000008 exv99w03.htm; "
            "secondary corroboration: tejhq/indian-markets actions)."
        ),
    },
    {
        "ex_date": date(2025, 10, 27),
        "dividend_kind": "interim",
        "cash_amount": Decimal("23.00"),
        "filename": "infy_div_2025_10_27.htm",
        "url": ("https://www.sec.gov/Archives/edgar/data/1067491/000106749125000034/exv99w03.htm"),
        "published_at": datetime(2025, 10, 16, 12, 0, tzinfo=UTC),
        "expected_pattern": r"interim\s+dividend\s+of\s+[^0-9]{0,5}23",
        "notes": (
            "FY26 Interim Dividend INR 23.00/share (SEC 6-K 0001067491-25-000034 exv99w03.htm; "
            "secondary corroboration: tejhq/indian-markets actions)."
        ),
    },
)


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


def _strip_html(raw_html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw_html)).strip()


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
        pages_manifest = raw_dir / f"tejhq_nse_{sym}_pages.json"
        if not target.exists() or not pages_manifest.exists():
            all_rows: list[dict[str, Any]] = []
            page_records: list[dict[str, Any]] = []
            offset = 0
            length = 100
            where_clause = f'"symbol"=\'{sym}\' AND "year">=2024'
            num_rows_total: int | None = None
            while True:
                resp = _get_with_retry(
                    "https://datasets-server.huggingface.co/filter",
                    params={
                        "dataset": "tejhq/indian-markets",
                        "config": "nse",
                        "split": "train",
                        "where": where_clause,
                        "offset": offset,
                        "length": length,
                    },
                    timeout=30,
                )
                raw_bytes = resp.content
                data = resp.json()
                rows = [x["row"] for x in data.get("rows", [])]
                if num_rows_total is None:
                    num_rows_total = int(data.get("num_rows_total", 0))
                    if num_rows_total <= 0:
                        raise ValueError(f"Empty dataset returned for {sym}.")
                if not rows:
                    raise ValueError(
                        f"Incomplete pagination for {sym}: got 0 rows at offset={offset} "
                        f"out of {num_rows_total}."
                    )
                page_fn = f"tejhq_nse_{sym}_page_{offset}.json"
                (raw_dir / page_fn).write_bytes(raw_bytes)
                page_records.append(
                    {
                        "page_file": page_fn,
                        "dataset": "tejhq/indian-markets",
                        "config": "nse",
                        "split": "train",
                        "where": where_clause,
                        "offset": offset,
                        "length": length,
                        "returned_rows": len(rows),
                        "num_rows_total": num_rows_total,
                        "http_status": resp.status_code,
                        "source_url": str(resp.url),
                        "retrieved_at": datetime.now(UTC).isoformat(),
                        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
                    }
                )
                all_rows.extend(rows)
                offset += len(rows)
                if offset >= num_rows_total:
                    break
                time.sleep(0.2)
            if len(all_rows) != num_rows_total:
                raise ValueError(
                    f"Row count mismatch for {sym}: expected {num_rows_total}, got {len(all_rows)}."
                )
            pages_manifest.write_text(json.dumps(page_records, indent=2), encoding="utf-8")
            target.write_text(json.dumps(all_rows, indent=2), encoding="utf-8")
        paths[f"nse_{sym}"] = target
        paths[f"nse_{sym}_pages"] = pages_manifest

    infy_htm = raw_dir / "infy_indas_fy25_exv99w03.htm"
    if not infy_htm.exists():
        resp = _get_with_retry(
            INFY_6K_URL,
            headers={"User-Agent": "EQUITYINTEL pilot-validation@example.com"},
            timeout=30,
        )
        infy_htm.write_bytes(resp.content)
    paths["infy_filing"] = infy_htm

    for ev in INFY_DIVIDEND_EVENTS:
        ev_path = raw_dir / ev["filename"]
        if not ev_path.exists():
            resp = _get_with_retry(
                ev["url"],
                headers={"User-Agent": "EQUITYINTEL pilot-validation@example.com"},
                timeout=30,
            )
            ev_path.write_bytes(resp.content)
        paths[ev["filename"]] = ev_path

    for key, fn, url in (
        ("ireda_pib_fy25", "ireda_pib_fy25.html", IREDA_PIB_FY25_URL),
        ("ireda_pib_fy24", "ireda_pib_fy24.html", IREDA_PIB_FY24_URL),
    ):
        p = raw_dir / fn
        if not p.exists():
            resp = _get_with_retry(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            p.write_bytes(resp.content)
        paths[key] = p

    actions_pages = raw_dir / "tejhq_actions_INFY_pages.json"
    actions_path = raw_dir / "tejhq_actions_INFY.json"
    if not actions_path.exists() or not actions_pages.exists():
        all_action_rows: list[dict[str, Any]] = []
        action_page_records: list[dict[str, Any]] = []
        offset = 0
        length = 100
        where_clause = "\"symbol\"='INFY'"
        num_rows_total: int | None = None
        while True:
            resp = _get_with_retry(
                "https://datasets-server.huggingface.co/filter",
                params={
                    "dataset": "tejhq/indian-markets",
                    "config": "actions",
                    "split": "train",
                    "where": where_clause,
                    "offset": offset,
                    "length": length,
                },
                timeout=30,
            )
            raw_bytes = resp.content
            data = resp.json()
            rows = [x["row"] for x in data.get("rows", [])]
            if num_rows_total is None:
                num_rows_total = int(data.get("num_rows_total", 0))
                if num_rows_total <= 0:
                    raise ValueError("Empty actions dataset returned for INFY.")
            if not rows:
                raise ValueError(
                    f"Incomplete actions pagination for INFY: got 0 rows at offset={offset} "
                    f"out of {num_rows_total}."
                )
            page_fn = f"tejhq_actions_INFY_page_{offset}.json"
            (raw_dir / page_fn).write_bytes(raw_bytes)
            action_page_records.append(
                {
                    "page_file": page_fn,
                    "dataset": "tejhq/indian-markets",
                    "config": "actions",
                    "split": "train",
                    "where": where_clause,
                    "offset": offset,
                    "length": length,
                    "returned_rows": len(rows),
                    "num_rows_total": num_rows_total,
                    "http_status": resp.status_code,
                    "source_url": str(resp.url),
                    "retrieved_at": datetime.now(UTC).isoformat(),
                    "sha256": hashlib.sha256(raw_bytes).hexdigest(),
                }
            )
            all_action_rows.extend(rows)
            offset += len(rows)
            if offset >= num_rows_total:
                break
            time.sleep(0.2)
        if len(all_action_rows) != num_rows_total:
            raise ValueError(
                f"Actions row count mismatch for INFY: expected {num_rows_total}, "
                f"got {len(all_action_rows)}."
            )
        actions_pages.write_text(json.dumps(action_page_records, indent=2), encoding="utf-8")
        actions_path.write_text(json.dumps(all_action_rows, indent=2), encoding="utf-8")
    paths["actions_INFY"] = actions_path
    paths["actions_INFY_pages"] = actions_pages

    return paths


def validate_market_dataset_rows(
    rows: Any,
    *,
    expected_symbol: str,
    expected_series: str = "EQ",
) -> tuple[date, date]:
    """Validate TejHQ/NSE dataset rows before ingestion."""
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"Market dataset for {expected_symbol} is empty or not a list.")

    seen_dates: set[date] = set()
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"Row {idx} for {expected_symbol} is not an object.")
        if row.get("symbol") != expected_symbol:
            raise ValueError(
                f"Symbol mismatch at row {idx}: expected {expected_symbol}, "
                f"got {row.get('symbol')!r}."
            )
        if row.get("series") != expected_series:
            raise ValueError(
                f"Series mismatch at row {idx}: expected {expected_series}, "
                f"got {row.get('series')!r}."
            )
        raw_date = row.get("date")
        if not isinstance(raw_date, str):
            raise ValueError(f"Missing/invalid date at row {idx}.")
        trading_date = date.fromisoformat(raw_date)
        if trading_date in seen_dates:
            raise ValueError(f"Duplicate trading_date {trading_date} in {expected_symbol}.")
        seen_dates.add(trading_date)

        try:
            o = Decimal(str(row["open"]))
            h = Decimal(str(row["high"]))
            low = Decimal(str(row["low"]))
            c = Decimal(str(row["close"]))
            vol = int(row["volume"])
        except (KeyError, InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError(f"Malformed OHLCV values at row {idx}: {exc}") from exc

        if o <= 0 or h <= 0 or low <= 0 or c <= 0:
            raise ValueError(f"Non-positive OHLC price at row {idx} ({trading_date}).")
        if h < max(o, c) or low > min(o, c) or low > h:
            raise ValueError(f"Invalid OHLC envelope at row {idx} ({trading_date}).")
        if vol < 0:
            raise ValueError(f"Negative volume at row {idx} ({trading_date}).")

    return min(seen_dates), max(seen_dates)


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


def _table_text(table: list[list[str]]) -> str:
    return " ".join(" ".join(r) for r in table)


def _find_table_by_markers(
    tables: list[list[list[str]]],
    required_markers: tuple[str, ...],
    name: str,
) -> list[list[str]]:
    matches = [t for t in tables if all(m in _table_text(t) for m in required_markers)]
    if len(matches) != 1:
        raise ValueError(
            f"Expected exactly 1 '{name}' table matching {required_markers}, found {len(matches)}."
        )
    return matches[0]


def _extract_fy_column_indices(
    table: list[list[str]],
    *,
    header_markers: tuple[str, ...],
    years: tuple[str, str] = ("2025", "2024"),
) -> tuple[int, int]:
    """Identify the column indices for FY25 and FY24 from table header rows."""
    header_rows = table[:4]
    if not any(all(m in " ".join(r) for m in header_markers) for r in header_rows):
        raise ValueError(f"Missing expected statement header markers: {header_markers}")
    for row in header_rows:
        cells = [c for c in row if c]
        if len(cells) >= 2 and cells[-2] == years[0] and cells[-1] == years[1]:
            return -2, -1
        if any(years[0] in c for c in cells) and any(years[1] in c for c in cells):
            idx_25 = next(i for i in range(len(cells) - 1, -1, -1) if years[0] in cells[i])
            idx_24 = next(i for i in range(len(cells) - 1, -1, -1) if years[1] in cells[i])
            if idx_25 != idx_24:
                return -(len(cells) - idx_25), -(len(cells) - idx_24)
    raise ValueError(f"Could not locate fiscal year columns {years} in header rows.")


def parse_infy_indas_html(html_text: str) -> dict[str, dict[str, Decimal]]:
    """Structurally validate and extract FY25 & FY24 Consolidated Ind AS figures (INR Crore)."""
    plain = _strip_html(html_text)
    if "Infosys Limited" not in plain or "Ind AS" not in plain:
        raise ValueError("Source HTML does not appear to be an Infosys Ind AS filing.")

    parser = _HtmlTableParser()
    parser.feed(html_text)

    t_pnl = _find_table_by_markers(
        parser.tables,
        (
            "Revenue from operations",
            "Other income, net",
            "Finance cost",
            "Profit before tax",
            "Profit for the period",
        ),
        "Consolidated P&L",
    )
    t_bs = _find_table_by_markers(
        parser.tables,
        ("ASSETS", "Total Assets", "Total equity", "Total equity and liabilities"),
        "Consolidated Balance Sheet",
    )
    t_cf = _find_table_by_markers(
        parser.tables,
        (
            "Cash flow from operating activities",
            "Net cash generated by operating activities",
            "Net cash used in investing activities",
        ),
        "Consolidated Cash Flow",
    )

    pnl_25, pnl_24 = _extract_fy_column_indices(t_pnl, header_markers=("Year ended March 31,",))
    bs_25, bs_24 = _extract_fy_column_indices(
        t_bs, header_markers=("March 31, 2025", "March 31, 2024")
    )
    cf_25, cf_24 = _extract_fy_column_indices(t_cf, header_markers=("Year ended March 31,",))

    def _clean_num(raw: str) -> Decimal:
        s = raw.replace(",", "").strip()
        if s.startswith("(") and s.endswith(")"):
            s = "-" + s[1:-1]
        try:
            return Decimal(s)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid numeric cell {raw!r} in Infosys HTML.") from exc

    def _extract_2col(
        table: list[list[str]], label: str, col_25: int, col_24: int
    ) -> tuple[Decimal, Decimal]:
        for row in table:
            cells = [c for c in row if c]
            if cells and cells[0].startswith(label):
                return _clean_num(cells[col_25]), _clean_num(cells[col_24])
        raise ValueError(f"Required row label not found in Infosys statement: {label!r}")

    rev_25, rev_24 = _extract_2col(t_pnl, "Revenue from operations", pnl_25, pnl_24)
    oth_25, oth_24 = _extract_2col(t_pnl, "Other income, net", pnl_25, pnl_24)
    tot_inc_25, tot_inc_24 = _extract_2col(t_pnl, "Total Income", pnl_25, pnl_24)
    fin_cost_25, fin_cost_24 = _extract_2col(t_pnl, "Finance cost", pnl_25, pnl_24)
    tot_exp_25, tot_exp_24 = _extract_2col(t_pnl, "Total expenses", pnl_25, pnl_24)
    pbt_25, pbt_24 = _extract_2col(t_pnl, "Profit before tax", pnl_25, pnl_24)
    pat_25, pat_24 = _extract_2col(t_pnl, "Profit for the period", pnl_25, pnl_24)
    eps_b_25, eps_b_24 = _extract_2col(t_pnl, "Basic (in", pnl_25, pnl_24)
    eps_d_25, eps_d_24 = _extract_2col(t_pnl, "Diluted (in", pnl_25, pnl_24)

    # Derived EBIT: operating revenue minus operating expenses excluding finance cost.
    # Equivalently: (Total Income - Other income, net) - (Total expenses - Finance cost).
    ebit_25 = (tot_inc_25 - oth_25) - (tot_exp_25 - fin_cost_25)
    ebit_24 = (tot_inc_24 - oth_24) - (tot_exp_24 - fin_cost_24)

    ca_25, ca_24 = _extract_2col(t_bs, "Total current assets", bs_25, bs_24)
    cash_25, cash_24 = _extract_2col(t_bs, "Cash and cash equivalents", bs_25, bs_24)
    ta_25, ta_24 = _extract_2col(t_bs, "Total Assets", bs_25, bs_24)
    eq_25, eq_24 = _extract_2col(t_bs, "Total equity", bs_25, bs_24)
    cl_25, cl_24 = _extract_2col(t_bs, "Total current liabilities", bs_25, bs_24)
    tel_25, tel_24 = _extract_2col(t_bs, "Total equity and liabilities", bs_25, bs_24)

    ocf_25, ocf_24 = _extract_2col(t_cf, "Net cash generated by operating activities", cf_25, cf_24)
    capex_raw_25, capex_raw_24 = _extract_2col(
        t_cf, "Expenditure on property, plant and equipment and intangibles", cf_25, cf_24
    )
    icf_25, icf_24 = _extract_2col(t_cf, "Net cash used in investing activities", cf_25, cf_24)
    fcf_25, fcf_24 = _extract_2col(t_cf, "Net cash used in financing activities", cf_25, cf_24)
    net_cf_25, net_cf_24 = _extract_2col(
        t_cf, "Net increase / (decrease) in cash and cash equivalents", cf_25, cf_24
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
            "operating_cash_flow": ocf_24,
            "investing_cash_flow": icf_24,
            "financing_cash_flow": fcf_24,
            "net_change_in_cash": net_cf_24,
            "capital_expenditure": abs(capex_raw_24),
        },
    }


def parse_ireda_pib_fy25(raw_html: str) -> dict[str, Decimal]:
    """Extract only directly stated FY2024-25 Standalone metrics from PIB PRID=2121943."""
    text = _strip_html(raw_html).replace("\u20b9", "INR ")
    marker = "Key Financial Highlights (Standalone)"
    idx = text.find(marker)
    if idx < 0:
        raise ValueError("Missing Standalone highlights section in IREDA PIB FY25 release.")
    fy_idx = text.find("FY2024-25 vs FY2023-24:", idx)
    if fy_idx < 0:
        raise ValueError("Missing FY2024-25 vs FY2023-24 subsection in IREDA PIB FY25 release.")
    section = text[fy_idx : fy_idx + 500]

    def _match_crore(pattern: str, field: str) -> Decimal:
        m = re.search(pattern, section, re.IGNORECASE)
        if not m:
            raise ValueError(f"Could not locate {field} in IREDA PIB FY25 release.")
        return Decimal(m.group(1).replace(",", ""))

    return {
        "profit_after_tax": _match_crore(
            r"Profit After Tax \(PAT\):\s*(?:INR|Rs\.?)?\s*([\d,]+(?:\.\d+)?)\s*crore",
            "profit_after_tax",
        ),
        "profit_before_tax": _match_crore(
            r"Profit Before Tax \(PBT\):\s*(?:INR|Rs\.?)?\s*([\d,]+(?:\.\d+)?)\s*crore",
            "profit_before_tax",
        ),
        "revenue_from_operations": _match_crore(
            r"Revenue from Operations:\s*(?:INR|Rs\.?)?\s*([\d,]+(?:\.\d+)?)\s*crore",
            "revenue_from_operations",
        ),
        "total_equity": _match_crore(
            r"Net Worth:\s*(?:INR|Rs\.?)?\s*([\d,]+(?:\.\d+)?)\s*crore",
            "total_equity",
        ),
    }


def parse_ireda_pib_fy24(raw_html: str) -> dict[str, Decimal]:
    """Extract only directly stated FY2023-24 Standalone metrics from PIB PRID=2018321."""
    text = _strip_html(raw_html)
    marker = "The annual financial highlights for the FY 2023-24"
    idx = text.find(marker)
    if idx < 0:
        raise ValueError("Missing FY 2023-24 annual highlights in IREDA PIB FY24 release.")
    section = text[idx : idx + 700]

    def _match_val(pattern: str, field: str) -> Decimal:
        m = re.search(pattern, section, re.IGNORECASE)
        if not m:
            raise ValueError(f"Could not locate {field} in IREDA PIB FY24 release.")
        return Decimal(m.group(1).replace(",", ""))

    return {
        "profit_before_tax": _match_val(
            r"Profit Before Tax:\s*Rs\.?\s*([\d,]+(?:\.\d+)?)\s*crores?",
            "profit_before_tax",
        ),
        "profit_after_tax": _match_val(
            r"Profit After Tax:\s*Rs\.?\s*([\d,]+(?:\.\d+)?)\s*crores?",
            "profit_after_tax",
        ),
        "total_equity": _match_val(
            r"Net worth:\s*Rs\.?\s*([\d,]+(?:\.\d+)?)\s*crores?",
            "total_equity",
        ),
        "net_npa": _match_val(
            r"Net NPAs:\s*([\d,]+(?:\.\d+)?)%",
            "net_npa",
        ),
    }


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
    raw_content_type: str,
    transformation_id: str,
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
                content_type=raw_content_type,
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
            transformation_id=transformation_id,
            normalization_status="normalized",
            normalized_data_json={
                "company_id": str(company_id),
                "fiscal_year": fiscal_year,
                "period_end": period_end.isoformat(),
                "reporting_basis": reporting_basis,
                "source_url": filing_reference,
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


def parse_dividend_record_date(raw_html: str) -> date | None:
    """Extract an explicitly stated dividend record date from an Infosys 6-K HTML filing."""
    plain = _strip_html(raw_html)
    m = re.search(
        r"record\s+date\s+for\s+the\s+(?:purpose\s+of\s+the\s+)?payment\s+"
        r"(?:of\s+(?:final(?:\s+and\s+special)?\s+)?dividend\s+)?is\s+"
        r"([A-Za-z]+\s+\d{1,2},\s+\d{4})",
        plain,
        re.IGNORECASE,
    )
    if not m:
        return None
    return datetime.strptime(m.group(1), "%B %d, %Y").date()


def parse_subject_dividend_components(raw_subject: str) -> list[tuple[str, Decimal]]:
    """Parse individual dividend components (label, amount) from NSE raw_subject."""
    matches = re.findall(
        r"((?:Special|Interim|Final)?\s*Dividend)\s*-\s*Rs\.?\s*(\d+(?:\.\d+)?)\s*Per\s*Share",
        raw_subject,
        re.IGNORECASE,
    )
    return [(lbl.strip().lower(), Decimal(amt)) for lbl, amt in matches]


def parse_exchange_dividend_evidence(
    rows: list[dict[str, Any]], *, expected_symbol: str = "INFY"
) -> dict[date, list[dict[str, Any]]]:
    """Extract all NSE corporate-action dividend records per ex_date without overwriting."""
    by_ex_date: dict[date, list[dict[str, Any]]] = {}
    for row in rows:
        if (
            row.get("symbol") == expected_symbol
            and row.get("exchange") == "NSE"
            and row.get("type") == "dividend"
            and row.get("ex_date")
        ):
            ex_d = date.fromisoformat(str(row["ex_date"]))
            rec_d = date.fromisoformat(str(row["record_date"])) if row.get("record_date") else None
            raw_subj = str(row.get("raw_subject") or "")
            by_ex_date.setdefault(ex_d, []).append(
                {
                    "ex_date": ex_d,
                    "record_date": rec_d,
                    "type": row.get("type"),
                    "cash_amount": Decimal(str(row["cash_amount"]))
                    if row.get("cash_amount") is not None
                    else None,
                    "raw_subject": raw_subj,
                    "components": parse_subject_dividend_components(raw_subj),
                }
            )
    return by_ex_date


def _evidence_identity_key(rec: dict[str, Any]) -> tuple[Any, ...]:
    return (
        rec.get("ex_date"),
        rec.get("record_date"),
        rec.get("type"),
        rec.get("cash_amount"),
        str(rec.get("raw_subject") or "").strip(),
        tuple(rec.get("components") or ()),
    )


def verify_exchange_dividend_evidence(
    exchange_evidence: list[dict[str, Any]] | dict[str, Any] | None,
    *,
    ex_date: date,
    parsed_record_date: date | None,
    cash_amount: Decimal,
    dividend_kind: str,
) -> bool:
    """Verify unambiguous exchange-feed evidence; reject conflicting duplicates."""
    if exchange_evidence is None or parsed_record_date is None:
        return False

    records = (
        [exchange_evidence] if isinstance(exchange_evidence, dict) else list(exchange_evidence)
    )
    if not records:
        return False

    unique_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
    for rec in records:
        unique_by_key[_evidence_identity_key(rec)] = rec
    if len(unique_by_key) > 1:
        return False

    record = next(iter(unique_by_key.values()))
    if (
        record.get("type") != "dividend"
        or record.get("ex_date") != ex_date
        or record.get("record_date") != parsed_record_date
    ):
        return False

    structured_amt = record.get("cash_amount")
    if not isinstance(structured_amt, Decimal) or structured_amt <= 0:
        return False

    components: list[tuple[str, Decimal]] = record.get("components") or []
    if not components:
        return False

    if len(components) == 1:
        _, comp_amt = components[0]
        return comp_amt == structured_amt and structured_amt == cash_amount

    # Multiple components (e.g. Special Rs 8 + Final/Ordinary Rs 20 => aggregate Rs 28):
    # structured cash_amount must equal the exact sum of components, and the non-special
    # component (or matching dividend_kind) must unambiguously equal cash_amount.
    if sum(amt for _, amt in components) != structured_amt:
        return False
    if dividend_kind == "special":
        matching = [amt for lbl, amt in components if "special" in lbl and amt == cash_amount]
    else:
        matching = [amt for lbl, amt in components if "special" not in lbl and amt == cash_amount]
    return len(matching) == 1


def _register_dividend_if_absent(
    db: Session,
    *,
    security_id: UUID,
    data_source_id: UUID,
    ex_date: date,
    dividend_kind: str,
    cash_amount: Decimal,
    source_reference: str,
    published_at: datetime,
    raw_html: str,
    expected_pattern: str,
    exchange_evidence: list[dict[str, Any]] | dict[str, Any] | None,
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

    plain = _strip_html(raw_html)
    amount_ok = bool(re.search(expected_pattern, plain, re.IGNORECASE))
    parsed_record_date = parse_dividend_record_date(raw_html)
    exchange_ok = verify_exchange_dividend_evidence(
        exchange_evidence,
        ex_date=ex_date,
        parsed_record_date=parsed_record_date,
        cash_amount=cash_amount,
        dividend_kind=dividend_kind,
    )

    is_verified = amount_ok and parsed_record_date is not None and exchange_ok
    ca_service.register_corporate_action(
        db,
        CorporateActionCreate(
            security_id=security_id,
            data_source_id=data_source_id,
            action_type="DIVIDEND",
            ex_date=ex_date,
            record_date=parsed_record_date,
            cash_amount=cash_amount,
            currency="INR",
            verification_status="verified" if is_verified else "unverified",
            source_reference=source_reference,
            published_at=published_at,
            raw_payload_text=raw_html,
            notes=notes,
        ),
    )
    return True


def validate_and_reconstruct_market_pages(
    pages_meta: Any,
    *,
    raw_dir: Path,
    expected_symbol: str,
    expected_where: str,
    expected_config: str = "nse",
) -> list[dict[str, Any]]:
    """Validate complete pagination sequence, metadata, and SHA-256 checksums."""
    if not isinstance(pages_meta, list) or not pages_meta:
        raise ValueError(f"Missing or empty pages manifest for {expected_symbol}.")

    reconstructed_rows: list[dict[str, Any]] = []
    expected_total: int | None = None
    expected_offset = 0
    seen_offsets: set[int] = set()

    for idx, page in enumerate(pages_meta):
        if not isinstance(page, dict):
            raise ValueError(f"Malformed page manifest entry at index {idx}.")
        if (
            page.get("dataset") != "tejhq/indian-markets"
            or page.get("config") != expected_config
            or page.get("split") != "train"
            or page.get("where") != expected_where
        ):
            raise ValueError(f"Request parameter mismatch in page {idx} for {expected_symbol}.")
        if page.get("http_status") != 200:
            raise ValueError(
                f"Page {page.get('page_file')} did not succeed (HTTP {page.get('http_status')})."
            )
        offset = page.get("offset")
        length = page.get("length")
        if not isinstance(offset, int) or not isinstance(length, int) or length <= 0:
            raise ValueError(f"Invalid offset/length in page {idx} for {expected_symbol}.")
        if offset in seen_offsets:
            raise ValueError(f"Duplicate offset {offset} in pagination for {expected_symbol}.")
        if offset != expected_offset:
            raise ValueError(
                f"Non-contiguous offset {offset} (expected {expected_offset}) "
                f"for {expected_symbol}."
            )
        seen_offsets.add(offset)
        datetime.fromisoformat(str(page.get("retrieved_at")))

        page_file = raw_dir / str(page["page_file"])
        if not page_file.exists():
            raise ValueError(f"Missing raw page file {page_file.name}.")
        raw_bytes = page_file.read_bytes()
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha != page.get("sha256"):
            raise ValueError(f"SHA-256 mismatch on raw market API page {page_file.name}.")

        payload_obj = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(payload_obj, dict) or not isinstance(payload_obj.get("rows"), list):
            raise ValueError(f"Malformed response body in page {page_file.name}.")
        page_rows = [x["row"] for x in payload_obj["rows"]]
        if not page_rows or len(page_rows) != page.get("returned_rows") or len(page_rows) > length:
            raise ValueError(f"Row count mismatch inside page {page_file.name}.")

        manifest_total = page.get("num_rows_total")
        body_total = payload_obj.get("num_rows_total")
        if (
            not isinstance(manifest_total, int)
            or not isinstance(body_total, int)
            or manifest_total <= 0
            or body_total != manifest_total
        ):
            raise ValueError(
                f"Total row count mismatch between body ({body_total}) and manifest "
                f"({manifest_total}) in {page_file.name}."
            )
        if expected_total is None:
            expected_total = manifest_total
        elif manifest_total != expected_total:
            raise ValueError(
                f"Inconsistent num_rows_total across pages: {manifest_total} vs {expected_total}."
            )

        reconstructed_rows.extend(page_rows)
        expected_offset += len(page_rows)

    if expected_total is None or len(reconstructed_rows) != expected_total:
        raise ValueError(
            f"Incomplete paginated dataset for {expected_symbol}: "
            f"expected {expected_total}, got {len(reconstructed_rows)}."
        )
    return reconstructed_rows


def _ingest_market_from_raw_json(
    db: Session,
    *,
    raw_path: Path,
    pages_manifest_path: Path,
    security: Security,
    data_source_id: UUID,
) -> Any:
    pages_meta = json.loads(pages_manifest_path.read_text(encoding="utf-8"))
    expected_where = f'"symbol"=\'{security.symbol}\' AND "year">=2024'
    reconstructed_rows = validate_and_reconstruct_market_pages(
        pages_meta,
        raw_dir=raw_path.parent,
        expected_symbol=security.symbol,
        expected_where=expected_where,
    )

    start_d, end_d = validate_market_dataset_rows(
        reconstructed_rows,
        expected_symbol=security.symbol,
        expected_series=security.series or "EQ",
    )
    dataset_ref = f"{TEJHQ_DATASET_URL}#config=nse&split=train&symbol={security.symbol}"

    # Preserve every exact HTTP page response body as its own retrieval + raw payload
    if (
        md_service.query_ohlcv(
            db, security.id, start_date=start_d, end_date=end_d
        ).observed_sessions
        == 0
    ):
        for page in pages_meta:
            page_text = (raw_path.parent / str(page["page_file"])).read_text(encoding="utf-8")
            ret = prov_service.record_retrieval(
                db,
                SourceRetrievalCreate(
                    data_source_id=data_source_id,
                    retrieval_status="succeeded",
                    source_url=str(page["source_url"]),
                    retrieved_at=datetime.fromisoformat(str(page["retrieved_at"])),
                    published_at=datetime.combine(end_d, datetime.min.time(), tzinfo=UTC),
                    raw_payload=RawPayloadCreate(
                        content_type="application/json",
                        raw_content=page_text,
                    ),
                ),
            )
            prov_service.create_normalized_record(
                db,
                NormalizedRecordCreate(
                    data_source_id=data_source_id,
                    retrieval_id=ret.id,
                    raw_payload_id=ret.raw_payload_id,
                    record_domain="market_data_api_page",
                    transformation_id="tejhq_hf_page.v1",
                    normalization_status="normalized",
                    normalized_data_json=page,
                ),
            )

    csv_text, _, _ = _rows_to_nse_csv(reconstructed_rows)
    return md_service.ingest_daily_ohlcv(
        db,
        MarketDataIngestRequest(
            security_id=security.id,
            data_source_id=data_source_id,
            start_date=start_d,
            end_date=end_d,
            raw_csv=csv_text,
            source_reference=dataset_ref,
            published_at=datetime.combine(end_d, datetime.min.time(), tzinfo=UTC),
        ),
    )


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
    ireda_pib_source = _get_or_create_source(
        db,
        DataSourceCreate(
            provider_name="PIB Government of India (IREDA Audited Results)",
            source_type="EXCHANGE_FILING",
            base_url="https://www.pib.gov.in",
            licensing_status="permitted",
            expected_freshness_hours=168,
            notes=(
                "Official PIB Delhi releases for IREDA audited FY24/FY25 standalone results; "
                "official scanned PDF archived at ireda.in."
            ),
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

    ireda_md = _ingest_market_from_raw_json(
        db,
        raw_path=paths["nse_IREDA"],
        pages_manifest_path=paths["nse_IREDA_pages"],
        security=ireda_sec,
        data_source_id=tej_source.id,
    )
    infy_md = _ingest_market_from_raw_json(
        db,
        raw_path=paths["nse_INFY"],
        pages_manifest_path=paths["nse_INFY_pages"],
        security=infy_sec,
        data_source_id=tej_source.id,
    )

    actions_pages_meta = json.loads(paths["actions_INFY_pages"].read_text(encoding="utf-8"))
    action_rows = validate_and_reconstruct_market_pages(
        actions_pages_meta,
        raw_dir=paths["actions_INFY"].parent,
        expected_symbol="INFY",
        expected_where="\"symbol\"='INFY'",
        expected_config="actions",
    )
    exchange_dividends = parse_exchange_dividend_evidence(action_rows, expected_symbol="INFY")

    # Persist actions-feed page provenance idempotently even if CorporateAction rows exist
    existing_action_shas = {
        (nr.normalized_data_json or {}).get("sha256")
        for nr in db.scalars(
            select(NormalizedRecord).where(
                NormalizedRecord.record_domain == "corporate_action_exchange_feed_page"
            )
        ).all()
    }
    for page in actions_pages_meta:
        if page["sha256"] in existing_action_shas:
            continue
        page_text = (paths["actions_INFY"].parent / str(page["page_file"])).read_text(
            encoding="utf-8"
        )
        ex_ret = prov_service.record_retrieval(
            db,
            SourceRetrievalCreate(
                data_source_id=tej_source.id,
                retrieval_status="succeeded",
                source_url=str(page["source_url"]),
                retrieved_at=datetime.fromisoformat(str(page["retrieved_at"])),
                raw_payload=RawPayloadCreate(
                    content_type="application/json",
                    raw_content=page_text,
                ),
            ),
        )
        prov_service.create_normalized_record(
            db,
            NormalizedRecordCreate(
                data_source_id=tej_source.id,
                retrieval_id=ex_ret.id,
                raw_payload_id=ex_ret.raw_payload_id,
                record_domain="corporate_action_exchange_feed_page",
                transformation_id="tejhq_hf_actions_page.v1",
                normalization_status="normalized",
                normalized_data_json=page,
            ),
        )

    infy_divs_added = 0
    for ev in INFY_DIVIDEND_EVENTS:
        ev_html = paths[ev["filename"]].read_text(encoding="utf-8", errors="replace")
        if _register_dividend_if_absent(
            db,
            security_id=infy_sec.id,
            data_source_id=sec_edgar_source.id,
            ex_date=ev["ex_date"],
            dividend_kind=ev["dividend_kind"],
            cash_amount=ev["cash_amount"],
            source_reference=ev["url"],
            published_at=ev["published_at"],
            raw_html=ev_html,
            expected_pattern=ev["expected_pattern"],
            exchange_evidence=exchange_dividends.get(ev["ex_date"]),
            notes=ev["notes"],
        ):
            infy_divs_added += 1

    infy_raw_html = paths["infy_filing"].read_text(encoding="utf-8", errors="replace")
    infy_parsed = parse_infy_indas_html(infy_raw_html)
    infy_periods_added = 0
    for fy_key, p_start, p_end, fy_label, pub_dt in (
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
            datetime(2025, 4, 17, 12, 0, tzinfo=UTC),
        ),
    ):
        m = infy_parsed[fy_key]
        items = [
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="revenue_from_operations",
                original_label="Revenue from operations",
                reported_value=m["revenue_from_operations"],
                unit="crores",
                original_unit="INR Crore",
                notes="Reported in Consolidated Ind AS Statement of Profit & Loss.",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="other_income",
                original_label="Other income, net",
                reported_value=m["other_income"],
                unit="crores",
                original_unit="INR Crore",
                notes="Reported in Consolidated Ind AS Statement of Profit & Loss.",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="total_income",
                original_label="Total Income",
                reported_value=m["total_income"],
                unit="crores",
                original_unit="INR Crore",
                notes="Reported in Consolidated Ind AS Statement of Profit & Loss.",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="total_expenses",
                original_label="Total expenses",
                reported_value=m["total_expenses"],
                unit="crores",
                original_unit="INR Crore",
                notes="Reported in Consolidated Ind AS Statement of Profit & Loss.",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="finance_cost",
                original_label="Finance cost",
                reported_value=m["finance_cost"],
                unit="crores",
                original_unit="INR Crore",
                notes="Reported in Consolidated Ind AS Statement of Profit & Loss.",
            ),
            FinancialLineItemCreate(
                statement_type="income_statement",
                metric_key="ebit",
                original_label=(
                    "Operating profit (derived: (Total Income - Other income, net) "
                    "- (Total expenses - Finance cost))"
                ),
                reported_value=m["ebit"],
                unit="crores",
                original_unit="INR Crore",
                notes=(
                    "Derived metric (not a standalone Ind AS line): "
                    "(total_income - other_income) - (total_expenses - finance_cost)."
                ),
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
            raw_content=infy_raw_html,
            raw_content_type="text/html",
            transformation_id="infy_indas_6k_html.v1",
            line_items=items,
        )
        if created:
            infy_periods_added += 1

    # IREDA Standalone Audited Results parsed directly from downloaded PIB HTML releases
    ireda_fy25_html = paths["ireda_pib_fy25"].read_text(encoding="utf-8", errors="replace")
    ireda_fy24_html = paths["ireda_pib_fy24"].read_text(encoding="utf-8", errors="replace")
    ireda_fy25_vals = parse_ireda_pib_fy25(ireda_fy25_html)
    ireda_fy24_vals = parse_ireda_pib_fy24(ireda_fy24_html)

    ireda_periods_added = 0
    for p_start, p_end, fy_label, pub_dt, url, raw_html, items in (
        (
            date(2024, 4, 1),
            date(2025, 3, 31),
            "2024-25",
            datetime(2025, 4, 15, 19, 53, tzinfo=UTC),
            IREDA_PIB_FY25_URL,
            ireda_fy25_html,
            [
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="revenue_from_operations",
                    original_label="Revenue from Operations (Standalone FY2024-25)",
                    reported_value=ireda_fy25_vals["revenue_from_operations"],
                    unit="crores",
                    original_unit="INR Crore",
                    notes="PIB PRID=2121943 Key Financial Highlights (Standalone).",
                ),
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="profit_before_tax",
                    original_label="Profit Before Tax (PBT) (Standalone FY2024-25)",
                    reported_value=ireda_fy25_vals["profit_before_tax"],
                    unit="crores",
                    original_unit="INR Crore",
                    notes="PIB PRID=2121943 Key Financial Highlights (Standalone).",
                ),
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="profit_after_tax",
                    original_label="Profit After Tax (PAT) (Standalone FY2024-25)",
                    reported_value=ireda_fy25_vals["profit_after_tax"],
                    unit="crores",
                    original_unit="INR Crore",
                    notes="PIB PRID=2121943 Key Financial Highlights (Standalone).",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="total_equity",
                    original_label="Net Worth (Standalone FY2024-25)",
                    reported_value=ireda_fy25_vals["total_equity"],
                    unit="crores",
                    original_unit="INR Crore",
                    notes="PIB PRID=2121943 Key Financial Highlights (Standalone).",
                ),
            ],
        ),
        (
            date(2023, 4, 1),
            date(2024, 3, 31),
            "2023-24",
            datetime(2024, 4, 20, 15, 24, tzinfo=UTC),
            IREDA_PIB_FY24_URL,
            ireda_fy24_html,
            [
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="profit_before_tax",
                    original_label="Profit Before Tax (FY 2023-24)",
                    reported_value=ireda_fy24_vals["profit_before_tax"],
                    unit="crores",
                    original_unit="INR Crore",
                    notes="PIB PRID=2018321 annual financial highlights.",
                ),
                FinancialLineItemCreate(
                    statement_type="income_statement",
                    metric_key="profit_after_tax",
                    original_label="Profit After Tax (FY 2023-24)",
                    reported_value=ireda_fy24_vals["profit_after_tax"],
                    unit="crores",
                    original_unit="INR Crore",
                    notes="PIB PRID=2018321 annual financial highlights.",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="total_equity",
                    original_label="Net worth (FY 2023-24)",
                    reported_value=ireda_fy24_vals["total_equity"],
                    unit="crores",
                    original_unit="INR Crore",
                    notes="PIB PRID=2018321 annual financial highlights.",
                ),
                FinancialLineItemCreate(
                    statement_type="balance_sheet",
                    metric_key="net_npa",
                    original_label="Net NPAs (FY 2023-24)",
                    reported_value=ireda_fy24_vals["net_npa"],
                    unit="percentage",
                    original_unit="%",
                    notes="PIB PRID=2018321 annual financial highlights.",
                ),
            ],
        ),
    ):
        _, created = _ingest_period_if_absent(
            db,
            company_id=ireda_co.id,
            data_source_id=ireda_pib_source.id,
            period_start=p_start,
            period_end=p_end,
            fiscal_year=fy_label,
            reporting_frequency="annual",
            reporting_basis="standalone",
            published_at=pub_dt,
            filing_reference=url,
            raw_content=raw_html,
            raw_content_type="text/html",
            transformation_id="ireda_pib_html.v1",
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
