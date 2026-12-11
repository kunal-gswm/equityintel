"""Acquire and ingest paginated TejHQ NSE daily OHLCV bars for existing securities."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.market_data.models import MarketObservation
from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.provenance.service import compute_sha256
from app.securities.models import Security
from app.technicals import service as tech_service
from app.technicals.schemas import TechnicalCalculateRequest

TEJHQ_SOURCE_NAME = "TejHQ Indian Markets (NSE Bhavcopy Parquet)"
HF_FILTER_URL = "https://datasets-server.huggingface.co/filter"


def _get_tejhq_source(db: Session) -> DataSource:
    src = db.scalars(
        select(DataSource).where(DataSource.provider_name == TEJHQ_SOURCE_NAME)
    ).first()
    if src is not None:
        return src
    src = DataSource(
        provider_name=TEJHQ_SOURCE_NAME,
        source_type="MARKET_DATA",
        licensing_status="permitted",
        terms_reference="https://huggingface.co/datasets/tejhq/indian-markets",
        description="MIT pipeline (tejhq/tej-bazaar) over public NSE Bhavcopy files.",
        is_active=True,
    )
    db.add(src)
    db.commit()
    db.refresh(src)
    return src


def ingest_symbol_market_data(db: Session, symbol: str) -> dict[str, Any]:
    """Fetch paginated TejHQ NSE bars (>= 2024) and persist provenance + MarketObservations."""
    sec = db.scalars(
        select(Security).where(Security.exchange == "NSE", Security.symbol == symbol)
    ).first()
    if sec is None:
        raise ValueError(f"NSE security '{symbol}' not found in security master.")

    src = _get_tejhq_source(db)
    if src.licensing_status in {"prohibited", "unknown"}:
        raise ValueError(f"Source '{src.provider_name}' licensing is '{src.licensing_status}'.")

    where_clause = f'"symbol"=\'{symbol}\' AND "year">=2024'
    offset = 0
    length = 100
    num_rows_total: int | None = None
    pages: list[tuple[int, bytes, list[dict[str, Any]]]] = []

    try:
        while True:
            resp = httpx.get(
                HF_FILTER_URL,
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
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code} at offset {offset}")
            payload = resp.json()
            rows = [x["row"] for x in payload.get("rows", [])]
            if num_rows_total is None:
                num_rows_total = int(payload.get("num_rows_total", 0))
                if num_rows_total <= 0:
                    raise RuntimeError(f"No rows returned for {symbol}")
            if not rows:
                raise RuntimeError(f"Empty page at offset {offset}")
            pages.append((offset, resp.content, rows))
            offset += len(rows)
            if offset >= num_rows_total:
                break
    except Exception as exc:
        failed_ret = SourceRetrieval(
            data_source_id=src.id,
            security_id=sec.id,
            retrieved_at=datetime.now(UTC),
            retrieval_status="failed",
            source_reference=f"hf://tejhq/indian-markets?symbol={symbol}",
            error_detail=str(exc),
        )
        db.add(failed_ret)
        db.commit()
        raise

    existing_dates = set(
        db.scalars(
            select(MarketObservation.trading_date).where(
                MarketObservation.security_id == sec.id,
                MarketObservation.adjustment_policy == "unadjusted",
            )
        ).all()
    )

    inserted = 0
    latest_date: date | None = max(existing_dates) if existing_dates else None
    now_utc = datetime.now(UTC)

    for page_offset, raw_bytes, rows in pages:
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        checksum = compute_sha256(raw_text)
        ret = SourceRetrieval(
            data_source_id=src.id,
            security_id=sec.id,
            retrieved_at=now_utc,
            retrieval_status="succeeded",
            source_reference=f"hf://tejhq/indian-markets?symbol={symbol}&offset={page_offset}",
            payload_checksum=checksum,
            metadata_json={"symbol": symbol, "offset": page_offset, "row_count": len(rows)},
        )
        db.add(ret)
        db.flush()

        rp = RawPayload(
            retrieval_id=ret.id,
            content_type="application/json",
            raw_content=raw_text,
            payload_checksum=checksum,
            byte_size=len(raw_bytes),
        )
        db.add(rp)
        db.flush()

        norm = NormalizedRecord(
            data_source_id=src.id,
            retrieval_id=ret.id,
            raw_payload_id=rp.id,
            security_id=sec.id,
            record_domain="market_observation",
            transformation_id="tejhq_hf_page.v1",
            transformed_at=now_utc,
            normalization_status="normalized",
            normalized_data_json={"symbol": symbol, "offset": page_offset, "rows": len(rows)},
        )
        db.add(norm)
        db.flush()

        for row in rows:
            tdate = date.fromisoformat(str(row["date"])[:10])
            if tdate in existing_dates:
                continue
            existing_dates.add(tdate)
            if latest_date is None or tdate > latest_date:
                latest_date = tdate
            db.add(
                MarketObservation(
                    security_id=sec.id,
                    data_source_id=src.id,
                    retrieval_id=ret.id,
                    normalized_record_id=norm.id,
                    trading_date=tdate,
                    open=Decimal(str(row["open"])),
                    high=Decimal(str(row["high"])),
                    low=Decimal(str(row["low"])),
                    close=Decimal(str(row["close"])),
                    volume=int(row["volume"]),
                    adjustment_policy="unadjusted",
                    currency="INR",
                    price_unit="INR",
                    retrieved_at=now_utc,
                )
            )
            inserted += 1

    db.commit()

    tech_count = 0
    if latest_date is not None:
        tech_res = tech_service.calculate_indicators(
            db,
            sec.id,
            TechnicalCalculateRequest(adjustment_policy="unadjusted"),
        )
        tech_count = len(tech_res)

    return {
        "symbol": symbol,
        "security_id": str(sec.id),
        "total_remote_rows": num_rows_total,
        "inserted_bars": inserted,
        "latest_trading_date": latest_date.isoformat() if latest_date else None,
        "calculated_indicators": tech_count,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", nargs="+", default=["IRFC", "RVNL"])
    args = parser.parse_args()
    db = next(get_db())
    try:
        results = [ingest_symbol_market_data(db, sym) for sym in args.symbols]
        print(json.dumps(results, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
