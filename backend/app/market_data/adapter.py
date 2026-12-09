"""NSE official EOD Bhavcopy / historical CSV adapter and parser."""

import csv
import io
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin

import httpx

from app.security import redact_secrets, validate_public_destination

ALLOWED_NSE_HOSTS: frozenset[str] = frozenset(
    {
        "www.nseindia.com",
        "nseindia.com",
        "archives.nseindia.com",
        "nsearchives.nseindia.com",
    }
)
ALLOWED_PROVIDER_PORTS: frozenset[int] = frozenset({443})
MAX_PROVIDER_REDIRECTS = 3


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

    def __init__(
        self,
        *,
        allowed_hosts: frozenset[str] = ALLOWED_NSE_HOSTS,
        max_redirects: int = MAX_PROVIDER_REDIRECTS,
        client: httpx.Client | None = None,
    ) -> None:
        self.allowed_hosts = allowed_hosts
        self.max_redirects = max_redirects
        self._client = client

    def fetch_csv(self, url: str, timeout_seconds: float = 15.0) -> str:
        """Fetch raw CSV text from an NSE endpoint with controlled redirect validation."""
        try:
            current_url = validate_public_destination(
                url,
                require_https=True,
                allowed_hosts=self.allowed_hosts,
                allowed_ports=ALLOWED_PROVIDER_PORTS,
            )
        except ValueError as exc:
            raise ProviderFetchError(str(exc)) from exc

        headers = {
            "User-Agent": "EQUITYINTEL-Research/1.0",
            "Accept": "text/csv,application/csv,text/plain,*/*",
        }
        visited_urls: set[str] = set()

        try:
            cm = (
                nullcontext(self._client)
                if self._client is not None
                else httpx.Client(timeout=timeout_seconds, follow_redirects=False)
            )
            with cm as client:
                for hop in range(self.max_redirects + 1):
                    visited_urls.add(current_url)
                    response = client.get(current_url, headers=headers)
                    if response.is_redirect:
                        if hop >= self.max_redirects:
                            raise ProviderFetchError(
                                f"Maximum provider redirects ({self.max_redirects}) exceeded."
                            )
                        location = response.headers.get("location")
                        if not location or not location.strip():
                            raise ProviderFetchError(
                                "Provider redirect response missing Location header."
                            )
                        candidate_url = urljoin(current_url, location.strip())
                        try:
                            validated_target = validate_public_destination(
                                candidate_url,
                                require_https=True,
                                allowed_hosts=self.allowed_hosts,
                                allowed_ports=ALLOWED_PROVIDER_PORTS,
                            )
                        except ValueError as exc:
                            raise ProviderFetchError(str(exc)) from exc
                        if validated_target in visited_urls:
                            raise ProviderFetchError("Provider redirect loop detected.")
                        current_url = validated_target
                        continue
                    response.raise_for_status()
                    return response.text
                raise ProviderFetchError(
                    f"Maximum provider redirects ({self.max_redirects}) exceeded."
                )
        except ProviderFetchError:
            raise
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
