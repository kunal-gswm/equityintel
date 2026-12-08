"""Deterministic hand-calculated tests for technical indicators engine."""

from collections.abc import Generator
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.main import create_app
from app.market_data.models import MarketObservation


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_technicals.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    app = create_app(Settings(env="test", database_url="sqlite:///:memory:"))

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client


def _seed_ohlcv(
    client: TestClient,
    bars: list[tuple[str, str, str, str, str, int]],
    symbol: str = "TECHTEST",
    isin: str = "INE901A01011",
) -> tuple[str, str]:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": f"{symbol} Limited",
            "common_name": symbol,
            "allow_duplicate_name": True,
        },
    ).json()["id"]
    security_id = client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "isin": isin,
            "exchange": "NSE",
            "symbol": symbol,
            "series": "EQ",
        },
    ).json()["id"]
    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": f"NSE Bhavcopy {symbol}",
            "source_type": "MARKET_DATA",
            "licensing_status": "restricted",
        },
    ).json()["id"]

    lines = ["SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP"]
    for dt, o, h, l_px, c, v in bars:
        lines.append(f"{symbol},EQ,{o},{h},{l_px},{c},{v},{dt}")
    resp = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": bars[0][0],
            "end_date": bars[-1][0],
            "raw_csv": "\n".join(lines),
        },
    )
    assert resp.status_code == 201
    return security_id, source_id


def test_sma_ema_macd_bollinger_volume_sma_and_obv_hand_calculated(
    client: TestClient,
    db_session: Session,
) -> None:
    # Closes: [10, 12, 14, 14, 12, 18]
    # Volumes: [100, 200, 150, 300, 250, 400]
    bars = [
        ("2026-12-01", "10", "11", "9", "10", 100),
        ("2026-12-02", "11", "13", "10", "12", 200),
        ("2026-12-03", "13", "15", "12", "14", 150),
        ("2026-12-04", "14", "15", "13", "14", 300),
        ("2026-12-07", "13", "14", "11", "12", 250),
        ("2026-12-08", "15", "19", "14", "18", 400),
    ]
    security_id, _ = _seed_ohlcv(client, bars)

    resp = client.post(
        f"/api/v1/technicals/securities/{security_id}/calculate",
        json={
            "adjustment_policy": "unadjusted",
            "indicators": [
                {"indicator_id": "sma", "parameters": {"period": 3}},
                {"indicator_id": "ema", "parameters": {"period": 3}},
                {
                    "indicator_id": "macd",
                    "parameters": {"fast_period": 2, "slow_period": 3, "signal_period": 2},
                },
                {
                    "indicator_id": "bollinger_bands",
                    "parameters": {"period": 3, "std_dev_multiplier": "2"},
                },
                {"indicator_id": "volume_sma", "parameters": {"period": 3}},
                {"indicator_id": "obv", "parameters": {}},
            ],
        },
    )
    assert resp.status_code == 200

    # 1. SMA(3): warm-up 2 insufficient_data, then (10+12+14)/3=12, (12+14+14)/3=13.333333...
    sma_hist = client.get(
        f"/api/v1/technicals/securities/{security_id}/history",
        params={"indicator_id": "sma", "parameter_key": "period=3"},
    ).json()
    assert sma_hist[0]["status"] == "insufficient_data"
    assert sma_hist[1]["status"] == "insufficient_data"
    assert Decimal(sma_hist[2]["value"]) == Decimal("12.000000")
    assert Decimal(sma_hist[3]["value"]) == Decimal("13.333333")
    assert Decimal(sma_hist[5]["value"]) == Decimal("14.666667")  # (14+12+18)/3

    # 2. EMA(3): alpha = 2/(3+1) = 0.5; EMA[2] = 12, EMA[3] = 0.5*14 + 0.5*12 = 13,
    # EMA[4] = 0.5*12 + 0.5*13 = 12.5, EMA[5] = 0.5*18 + 0.5*12.5 = 15.25
    ema_hist = client.get(
        f"/api/v1/technicals/securities/{security_id}/history",
        params={"indicator_id": "ema", "parameter_key": "period=3"},
    ).json()
    assert Decimal(ema_hist[2]["value"]) == Decimal("12.000000")
    assert Decimal(ema_hist[3]["value"]) == Decimal("13.000000")
    assert Decimal(ema_hist[4]["value"]) == Decimal("12.500000")
    assert Decimal(ema_hist[5]["value"]) == Decimal("15.250000")

    # 3. MACD(2, 3, 2): EMA(2) alpha=2/3: [None, 11, 13, 13.666667, 12.555556, 16.185185]
    # MACD[2] = 13 - 12 = 1; MACD[3] = 13.666667 - 13 = 0.666667
    # Signal[3] = (1 + 0.666667)/2 = 0.833333; Hist[3] = 0.666667 - 0.833333 = -0.166667
    macd_hist = client.get(
        f"/api/v1/technicals/securities/{security_id}/history",
        params={"indicator_id": "macd"},
    ).json()
    assert macd_hist[2]["status"] == "insufficient_data"
    assert Decimal(macd_hist[2]["components_json"]["macd_line"]) == Decimal("1.000000")
    assert macd_hist[3]["status"] == "calculated"
    assert Decimal(macd_hist[3]["components_json"]["macd_line"]) == Decimal("0.666667")
    assert Decimal(macd_hist[3]["components_json"]["signal_line"]) == Decimal("0.833333")
    assert Decimal(macd_hist[3]["components_json"]["histogram"]) == Decimal("-0.166667")

    # 4. Bollinger Bands(3, 2) at idx 2 ([10, 12, 14]): mid=12, pop std=sqrt(8/3)=1.632993
    bb_hist = client.get(
        f"/api/v1/technicals/securities/{security_id}/history",
        params={"indicator_id": "bollinger_bands"},
    ).json()
    assert Decimal(bb_hist[2]["components_json"]["middle"]) == Decimal("12.000000")
    assert Decimal(bb_hist[2]["components_json"]["upper"]) == Decimal("15.265986")
    assert Decimal(bb_hist[2]["components_json"]["lower"]) == Decimal("8.734014")

    # 5. Volume SMA(3) at idx 2: (100+200+150)/3 = 150
    vsma = client.get(
        f"/api/v1/technicals/securities/{security_id}/history",
        params={"indicator_id": "volume_sma"},
    ).json()
    assert Decimal(vsma[2]["value"]) == Decimal("150.000000")

    # 6. OBV: [100, +200=300, +150=450, flat=450, -250=200, +400=600]
    obv = client.get(
        f"/api/v1/technicals/securities/{security_id}/history",
        params={"indicator_id": "obv"},
    ).json()
    assert [Decimal(x["value"]) for x in obv] == [
        Decimal("100.000000"),
        Decimal("300.000000"),
        Decimal("450.000000"),
        Decimal("450.000000"),
        Decimal("200.000000"),
        Decimal("600.000000"),
    ]

    # Source market observations remain unchanged
    orig = (
        db_session.query(MarketObservation)
        .filter(MarketObservation.security_id == UUID(security_id))
        .count()
    )
    assert orig == 6


def test_rsi_roc_atr_edge_cases_and_no_lookahead(client: TestClient) -> None:
    # Rising series -> RSI = 100; Falling -> RSI = 0; Flat -> RSI = 50
    rising = [
        ("2026-12-01", "10", "11", "9", "10", 100),
        ("2026-12-02", "11", "12", "10", "11", 100),
        ("2026-12-03", "12", "13", "11", "12", 100),
        ("2026-12-04", "13", "15", "12", "14", 100),
    ]
    sec_r, _ = _seed_ohlcv(client, rising, symbol="RISE", isin="INE902A01011")
    client.post(
        f"/api/v1/technicals/securities/{sec_r}/calculate",
        json={
            "indicators": [
                {"indicator_id": "rsi", "parameters": {"period": 2}},
                {"indicator_id": "roc", "parameters": {"period": 2}},
                {"indicator_id": "atr", "parameters": {"period": 2}},
            ]
        },
    )
    rsi_r = client.get(
        f"/api/v1/technicals/securities/{sec_r}/history",
        params={"indicator_id": "rsi"},
    ).json()
    assert rsi_r[1]["status"] == "insufficient_data"
    assert Decimal(rsi_r[2]["value"]) == Decimal("100.000000")

    # ROC(2) at idx 2: (12 - 10)/10 * 100 = 20.000000
    roc_r = client.get(
        f"/api/v1/technicals/securities/{sec_r}/history",
        params={"indicator_id": "roc"},
    ).json()
    assert Decimal(roc_r[2]["value"]) == Decimal("20.000000")

    # ATR(2) at idx 2: TR[1]=max(2,2,0)=2, TR[2]=max(2,2,0)=2 -> ATR[2]=2.000000
    # TR[3]=max(3, 3, 0)=3 -> ATR[3] = (2*1 + 3)/2 = 2.500000
    atr_r = client.get(
        f"/api/v1/technicals/securities/{sec_r}/history",
        params={"indicator_id": "atr"},
    ).json()
    assert Decimal(atr_r[2]["value"]) == Decimal("2.000000")
    assert Decimal(atr_r[3]["value"]) == Decimal("2.500000")

    # No-look-ahead test: compute on [:3] and compare day 2 against [:4]
    client.post(
        f"/api/v1/technicals/securities/{sec_r}/calculate",
        json={
            "start_date": "2026-12-01",
            "end_date": "2026-12-03",
            "indicators": [{"indicator_id": "atr", "parameters": {"period": 2}}],
        },
    )
    atr_sub = client.get(
        f"/api/v1/technicals/securities/{sec_r}/history",
        params={"indicator_id": "atr", "start_date": "2026-12-01", "end_date": "2026-12-03"},
    ).json()
    assert Decimal(atr_sub[2]["value"]) == Decimal("2.000000")

    # Flat series -> RSI = 50
    flat = [
        ("2026-12-01", "10", "10", "10", "10", 100),
        ("2026-12-02", "10", "10", "10", "10", 100),
        ("2026-12-03", "10", "10", "10", "10", 100),
    ]
    sec_f, _ = _seed_ohlcv(client, flat, symbol="FLAT", isin="INE903A01011")
    client.post(
        f"/api/v1/technicals/securities/{sec_f}/calculate",
        json={"indicators": [{"indicator_id": "rsi", "parameters": {"period": 2}}]},
    )
    rsi_f = client.get(
        f"/api/v1/technicals/securities/{sec_f}/history",
        params={"indicator_id": "rsi"},
    ).json()
    assert Decimal(rsi_f[2]["value"]) == Decimal("50.000000")


def test_adjusted_vs_unadjusted_isolation_and_parameter_validation(client: TestClient) -> None:
    bars = [
        ("2026-12-01", "1000", "1020", "980", "1000", 10000),
        ("2026-12-02", "1000", "1020", "980", "1000", 10000),
        ("2026-12-03", "200", "204", "196", "200", 50000),
    ]
    security_id, source_id = _seed_ohlcv(client, bars, symbol="SPLITIND", isin="INE904A01011")

    client.post(
        "/api/v1/corporate-actions",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "action_type": "SPLIT",
            "ex_date": "2026-12-03",
            "ratio_numerator": "5",
            "ratio_denominator": "1",
            "verification_status": "verified",
        },
    )
    client.post(
        "/api/v1/corporate-actions/adjust",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "target_policy": "split_bonus_adjusted",
        },
    )

    # Calculate SMA(3) & Volume SMA(3) on both policies
    for pol in ("unadjusted", "split_bonus_adjusted"):
        r = client.post(
            f"/api/v1/technicals/securities/{security_id}/calculate",
            json={
                "adjustment_policy": pol,
                "indicators": [
                    {"indicator_id": "sma", "parameters": {"period": 3}},
                    {"indicator_id": "volume_sma", "parameters": {"period": 3}},
                ],
            },
        )
        assert r.status_code == 200

    unadj_sma = client.get(
        f"/api/v1/technicals/securities/{security_id}/history",
        params={"indicator_id": "sma", "adjustment_policy": "unadjusted"},
    ).json()
    adj_sma = client.get(
        f"/api/v1/technicals/securities/{security_id}/history",
        params={"indicator_id": "sma", "adjustment_policy": "split_bonus_adjusted"},
    ).json()
    assert Decimal(unadj_sma[2]["value"]) == Decimal("733.333333")  # (1000+1000+200)/3
    assert Decimal(adj_sma[2]["value"]) == Decimal("200.000000")  # (200+200+200)/3

    adj_vsma = client.get(
        f"/api/v1/technicals/securities/{security_id}/history",
        params={"indicator_id": "volume_sma", "adjustment_policy": "split_bonus_adjusted"},
    ).json()
    assert Decimal(adj_vsma[2]["value"]) == Decimal("50000.000000")

    # Invalid parameters and total_return_adjusted policy rejected
    bad_params = client.post(
        f"/api/v1/technicals/securities/{security_id}/calculate",
        json={
            "indicators": [
                {
                    "indicator_id": "macd",
                    "parameters": {"fast_period": 26, "slow_period": 12, "signal_period": 9},
                }
            ]
        },
    )
    assert bad_params.status_code == 422

    bad_policy = client.post(
        f"/api/v1/technicals/securities/{security_id}/calculate",
        json={"adjustment_policy": "total_return_adjusted"},
    )
    assert bad_policy.status_code == 422

    # Catalogue endpoint returns all 9 indicators
    cat = client.get("/api/v1/technicals/catalogue")
    assert cat.status_code == 200
    assert len(cat.json()) == 9


def test_default_catalogue_run_with_55_bars_and_deterministic_rerun(client: TestClient) -> None:
    start = date(2026, 9, 1)
    bars = []
    for i in range(55):
        dt = (start + timedelta(days=i)).isoformat()
        px = str(100 + i)
        bars.append((dt, px, str(102 + i), str(99 + i), px, 1000 + i * 10))
    security_id, _ = _seed_ohlcv(client, bars, symbol="FULLRUN", isin="INE905A01011")

    r1 = client.post(f"/api/v1/technicals/securities/{security_id}/calculate", json={})
    assert r1.status_code == 200
    r2 = client.post(f"/api/v1/technicals/securities/{security_id}/calculate", json={})
    assert r2.status_code == 200
    assert len(r1.json()) == len(r2.json()) == 55 * 11  # 11 default parameter sets
