"""NSE official EOD Bhavcopy / historical CSV adapter and parser."""

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import httpx

from app.security import redact_secrets, validate_http_url


class ProviderFetchError(Exception):
    """Raised when the upstream market-data provider fails or times out."""


class ProviderParseError(Exception):
    """Raised when provider CSV data is malformed or violates OHLCV invariants."""


@dataclass(frozen=True)
class ParsedOhlcvBar:
    """Validated unadjusted daily OHLCV bar parsed from NSE CSV."""

    symbol: str
    series: str
    trading_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int


def _parse_date(raw: str) -> date:
    cleaned = raw.strip()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y", "%Y%m%d"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    raise ProviderParseError(f"unrecognized trading_date format: '{raw}'")


def _parse_decimal(raw: str, field_name: str) -> Decimal:
    try:
        value = Decimal(raw.strip())
    except InvalidOperation as exc:
        raise ProviderParseError(f"invalid decimal for {field_name}: '{raw}'") from exc
    if value <= 0:
        raise ProviderParseError(f"{field_name} must be positive, got {value}")
    return value


def _parse_volume(raw: str) -> int:
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ProviderParseError(f"invalid integer for volume: '{raw}'") from exc
    if value < 0:
        raise ProviderParseError(f"volume must be non-negative, got {value}")
    return value


def _pick(row: dict[str, str], *candidates: str) -> str:
    for key in candidates:
        if key in row and row[key] is not None and row[key].strip() != "":
            return row[key]
    raise ProviderParseError(f"missing required column among {candidates}")


class NseBhavcopyAdapter:
    """Adapter for NSE official EOD Bhavcopy CSV (classic and UDiFF headers)."""

    def fetch_csv(self, url: str, timeout_seconds: float = 15.0) -> str:
        """Fetch raw CSV text from an NSE endpoint."""
        try:
            validated_url = validate_http_url(url)
        except ValueError as exc:
            raise ProviderFetchError(str(exc)) from exc
        headers = {
            "User-Agent": "EQUITYINTEL-Research/1.0",
            "Accept": "text/csv,application/csv,text/plain,*/*",
        }
        try:
            with httpx.Client(timeout=timeout_seconds, follow_redirects=True) as client:
                response = client.get(validated_url, headers=headers)
                response.raise_for_status()
                return response.text
        except httpx.HTTPError as exc:
            raise ProviderFetchError(
                f"NSE provider request failed: {redact_secrets(str(exc))}"
            ) from exc

    def parse_csv(
        self,
        raw_csv: str,
        target_symbol: str,
        target_series: str | None = None,
    ) -> tuple[list[ParsedOhlcvBar], int, list[str]]:
        """Parse and validate daily OHLCV bars for target_symbol from NSE CSV."""
        if not raw_csv or not raw_csv.strip():
            raise ProviderParseError("provider CSV payload is empty")

        reader = csv.DictReader(io.StringIO(raw_csv.strip()))
        if not reader.fieldnames:
            raise ProviderParseError("provider CSV has no header row")

        normalized_fields = {f.strip().upper(): f for f in reader.fieldnames if f}
        bars_by_date: dict[date, ParsedOhlcvBar] = {}
        duplicate_rows = 0
        warnings: list[str] = []

        for raw_row in reader:
            row = {
                norm_key: (raw_row[orig_key] or "").strip()
                for norm_key, orig_key in normalized_fields.items()
            }
            symbol = _pick(row, "SYMBOL", "TCKRSYMB").upper()
            series = (row.get("SERIES") or row.get("SCTYSRS") or "").upper()

            if symbol != target_symbol.upper():
                continue
            if target_series and series and series != target_series.upper():
                continue

            trading_date = _parse_date(_pick(row, "TIMESTAMP", "DATE", "TRADDT", "TRADING_DATE"))
            open_px = _parse_decimal(_pick(row, "OPEN", "OPNPRIC"), "open")
            high_px = _parse_decimal(_pick(row, "HIGH", "HGHPRIC"), "high")
            low_px = _parse_decimal(_pick(row, "LOW", "LWPRIC"), "low")
            close_px = _parse_decimal(_pick(row, "CLOSE", "CLSPRIC"), "close")
            volume = _parse_volume(_pick(row, "TOTTRDQTY", "TTLTRADGVOL", "VOLUME"))

            if high_px < max(open_px, close_px, low_px):
                raise ProviderParseError(
                    f"invalid OHLC on {trading_date}: high ({high_px}) < max(open, close, low)"
                )
            if low_px > min(open_px, close_px):
                raise ProviderParseError(
                    f"invalid OHLC on {trading_date}: low ({low_px}) > min(open, close)"
                )

            bar = ParsedOhlcvBar(
                symbol=symbol,
                series=series,
                trading_date=trading_date,
                open=open_px,
                high=high_px,
                low=low_px,
                close=close_px,
                volume=volume,
            )

            existing = bars_by_date.get(trading_date)
            if existing is not None:
                duplicate_rows += 1
                if (
                    existing.open != bar.open
                    or existing.high != bar.high
                    or existing.low != bar.low
                    or existing.close != bar.close
                    or existing.volume != bar.volume
                ):
                    raise ProviderParseError(
                        f"conflicting duplicate bar for {symbol} on {trading_date}"
                    )
                warnings.append(f"duplicate identical bar ignored in payload on {trading_date}")
                continue

            bars_by_date[trading_date] = bar

        sorted_bars = [bars_by_date[d] for d in sorted(bars_by_date)]
        return sorted_bars, duplicate_rows, warnings
