"""Deterministic tests for Stage-1 valuation engine (ADR-0012)."""

from collections.abc import Generator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.config import Settings
from app.corporate_actions.models import CorporateAction
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.main import create_app
from app.market_data.models import MarketObservation
from app.quality.models import ValidationResult


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_valuations.db"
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


def _seed_issuer_security_and_provenance(
    client: TestClient,
    name: str,
    *,
    sector: str,
    industry: str | None = None,
    symbol: str,
    isin: str,
) -> tuple[str, str, str, str, str]:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": f"{name} Ltd",
            "common_name": name,
            "sector": sector,
            "industry": industry,
            "allow_duplicate_name": True,
        },
    ).json()["id"]
    sec_id = client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "exchange": "NSE",
            "symbol": symbol,
            "series": "EQ",
            "isin": isin,
            "security_type": "EQUITY",
            "listing_status": "ACTIVE",
        },
    ).json()["id"]
    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": f"Exchange Source {company_id[:8]}",
            "source_type": "EXCHANGE_FILING",
            "licensing_status": "permitted",
            "expected_freshness_hours": 48,
        },
    ).json()["id"]
    ret = client.post(
        "/api/v1/provenance/retrievals",
        json={
            "data_source_id": source_id,
            "retrieval_status": "succeeded",
            "raw_payload": {"content_type": "application/json", "raw_content": "{}"},
        },
    ).json()
    norm = client.post(
        "/api/v1/provenance/records",
        json={
            "data_source_id": source_id,
            "retrieval_id": ret["id"],
            "raw_payload_id": ret["raw_payload_id"],
            "record_domain": "financial_statement",
            "transformation_id": "xbrl.v1",
            "normalization_status": "normalized",
            "normalized_data_json": {"ok": True},
        },
    ).json()
    return company_id, sec_id, source_id, ret["id"], norm["id"]


def _add_period(
    client: TestClient,
    company_id: str,
    source_id: str,
    ret_id: str,
    norm_id: str,
    *,
    items: list[dict[str, str]],
    published_at: str = "2026-05-15T10:00:00Z",
    reporting_frequency: str = "annual",
    period_start: str = "2025-04-01",
    period_end: str = "2026-03-31",
    validate: bool = True,
) -> str:
    resp = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": period_start,
            "period_end": period_end,
            "fiscal_year": "FY2026",
            "reporting_frequency": reporting_frequency,
            "reporting_basis": "consolidated",
            "published_at": published_at,
            "currency": "INR",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    )
    assert resp.status_code == 201, resp.text
    period_id = resp.json()["id"]
    if items:
        ir = client.post(
            f"/api/v1/financials/periods/{period_id}/line-items",
            json={"items": items},
        )
        assert ir.status_code == 201, ir.text
    if validate:
        vr = client.post(f"/api/v1/quality/financial-periods/{period_id}/validate")
        assert vr.status_code == 200, vr.text
    return period_id


def _add_price(
    db: Session,
    sec_id: str,
    source_id: str,
    ret_id: str,
    norm_id: str,
    trading_date: date,
    close: str,
) -> None:
    p = Decimal(close)
    db.add(
        MarketObservation(
            security_id=UUID(sec_id),
            data_source_id=UUID(source_id),
            retrieval_id=UUID(ret_id),
            normalized_record_id=UUID(norm_id),
            trading_date=trading_date,
            open=p,
            high=p,
            low=p,
            close=p,
            volume=10000,
            currency="INR",
            price_unit="INR_PER_SHARE",
            adjustment_policy="unadjusted",
            retrieved_at=datetime.now(UTC),
        )
    )
    db.commit()


def test_methods_catalogue_and_deferred_rejection(client: TestClient) -> None:
    resp = client.get("/api/v1/valuations/methods")
    assert resp.status_code == 200
    methods = {m["method_id"]: m for m in resp.json()}
    assert methods["pe"]["stage"] == "stage_1"
    assert methods["pb"]["stage"] == "stage_1"
    assert methods["fcff_dcf"]["stage"] == "stage_1"
    assert methods["residual_income"]["stage"] == "stage_1"
    assert methods["ev_ebitda"]["stage"] == "stage_2_deferred"
    assert methods["ddm"]["stage"] == "stage_2_deferred"

    company_id, _, _, _, _ = _seed_issuer_security_and_provenance(
        client, "Deferred Co", sector="Manufacturing", symbol="DEFER", isin="INE001A01001"
    )
    bad = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "ev_ebitda", "valuation_date": "2026-06-01"},
    )
    assert bad.status_code == 422


def test_pe_split_alignment_temporal_and_staleness_controls(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, sec_id, source_id, ret_id, norm_id = _seed_issuer_security_and_provenance(
        client, "Split Op Co", sector="Manufacturing", symbol="SPLTOP", isin="INE001A01002"
    )
    period_id = _add_period(
        client,
        company_id,
        source_id,
        ret_id,
        norm_id,
        published_at="2026-05-15T10:00:00Z",
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "1200.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "Shares",
                "reported_value": "24.00",
                "unit": "crores",
            },
        ],
    )
    # Verified 2-for-1 split after period_end (2026-03-31) and before price_date (2026-06-01)
    db_session.add(
        CorporateAction(
            security_id=UUID(sec_id),
            exchange="NSE",
            action_type="SPLIT",
            ex_date=date(2026, 5, 10),
            ratio_numerator=Decimal("2"),
            ratio_denominator=Decimal("1"),
            currency="INR",
            unit="SHARES_RATIO",
            verification_status="verified",
            data_source_id=UUID(source_id),
            retrieval_id=UUID(ret_id),
            normalized_record_id=UUID(norm_id),
        )
    )
    _add_price(db_session, sec_id, source_id, ret_id, norm_id, date(2026, 6, 1), "625.00")

    # 1. Exact ADR-0012 Example 1: EPS_aligned = 50 * 0.5 = 25.00 -> P/E = 625 / 25 = 25.000000
    r1 = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-06-01", "security_id": sec_id},
    )
    assert r1.status_code == 201, r1.text
    d1 = r1.json()
    assert d1["status"] == "calculated"
    assert Decimal(d1["multiple_value"]) == Decimal("25.000000")
    assert d1["derived_metrics_json"]["eps_aligned"] == "25.000000"

    # 2. Future-published period rejected (published 2026-05-15 > valuation_date 2026-05-01)
    future_req = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={
            "method_id": "pe",
            "valuation_date": "2026-05-01",
            "financial_period_id": period_id,
            "security_id": sec_id,
        },
    )
    assert future_req.status_code == 422

    # 3. Observed-session proxy: 2026-06-01 (Mon) to 2026-06-05 (Fri) with no Fri bars -> gap=3
    stale_warn = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-06-05", "security_id": sec_id},
    )
    assert stale_warn.status_code == 201
    sw = stale_warn.json()
    assert sw["status"] == "calculated"
    assert "stale_market_price" in sw["warnings_json"]
    assert sw["derived_metrics_json"]["observed_session_proxy_gap"] == 3
    assert any("holiday_calendar_applied: false" in lim for lim in sw["limitations_json"])

    # 4. >5 missing sessions -> insufficient_data
    too_stale = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-06-15", "security_id": sec_id},
    )
    assert too_stale.status_code == 201
    assert too_stale.json()["status"] == "insufficient_data"


def test_pb_closing_shares_and_lender_asset_quality_gate(
    client: TestClient,
    db_session: Session,
) -> None:
    # Operating co without closing_diluted_shares -> insufficient_data (never substitutes WA shares)
    op_id, op_sec, op_src, op_ret, op_norm = _seed_issuer_security_and_provenance(
        client, "Op PB Co", sector="Manufacturing", symbol="OPPBC", isin="INE001A01003"
    )
    _add_period(
        client,
        op_id,
        op_src,
        op_ret,
        op_norm,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "WA Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "500.00",
                "unit": "crores",
            },
        ],
    )
    _add_price(db_session, op_sec, op_src, op_ret, op_norm, date(2026, 6, 1), "100.00")
    op_pb = client.post(
        f"/api/v1/valuations/companies/{op_id}/calculate",
        json={"method_id": "pb", "valuation_date": "2026-06-01", "security_id": op_sec},
    ).json()
    assert op_pb["status"] == "insufficient_data"
    assert "balance_sheet.closing_diluted_shares" in op_pb["missing_inputs_json"]

    # Lender without NPA/CRAR -> insufficient_data even with equity + closing_diluted_shares
    bank_id, bank_sec, b_src, b_ret, b_norm = _seed_issuer_security_and_provenance(
        client, "Strict Bank", sector="Banking", symbol="STRBNK", isin="INE001A01004"
    )
    p1 = _add_period(
        client,
        bank_id,
        b_src,
        b_ret,
        b_norm,
        items=[
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "16000.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "closing_diluted_shares",
                "original_label": "Closing Shares",
                "reported_value": "100.00",
                "unit": "crores",
            },
        ],
    )
    _add_price(db_session, bank_sec, b_src, b_ret, b_norm, date(2026, 6, 1), "480.00")
    no_npa = client.post(
        f"/api/v1/valuations/companies/{bank_id}/calculate",
        json={
            "method_id": "pb",
            "valuation_date": "2026-06-01",
            "security_id": bank_sec,
            "financial_period_id": p1,
        },
    ).json()
    assert no_npa["status"] == "insufficient_data"
    assert set(no_npa["missing_inputs_json"]) == {
        "balance_sheet.gross_npa",
        "balance_sheet.net_npa",
        "balance_sheet.capital_adequacy_ratio",
    }

    # Add NPA/CRAR -> ADR-0012 Example 2: P/B = 480 / (16000/100) = 3.000000
    client.post(
        f"/api/v1/financials/periods/{p1}/line-items",
        json={
            "items": [
                {
                    "statement_type": "balance_sheet",
                    "metric_key": "gross_npa",
                    "original_label": "GNPA",
                    "reported_value": "1.80",
                    "unit": "percentage",
                },
                {
                    "statement_type": "balance_sheet",
                    "metric_key": "net_npa",
                    "original_label": "NNPA",
                    "reported_value": "0.40",
                    "unit": "percentage",
                },
                {
                    "statement_type": "balance_sheet",
                    "metric_key": "capital_adequacy_ratio",
                    "original_label": "CRAR",
                    "reported_value": "17.20",
                    "unit": "percentage",
                },
            ]
        },
    )
    ok_pb = client.post(
        f"/api/v1/valuations/companies/{bank_id}/calculate",
        json={"method_id": "pb", "valuation_date": "2026-06-01", "security_id": bank_sec},
    ).json()
    assert ok_pb["status"] == "calculated"
    assert ok_pb["suitability_tier"] == "primary"
    assert Decimal(ok_pb["multiple_value"]) == Decimal("3.000000")

    # Lender fcff_dcf -> unsuitable
    unsuit = client.post(
        f"/api/v1/valuations/companies/{bank_id}/calculate",
        json={"method_id": "fcff_dcf", "valuation_date": "2026-06-01"},
    ).json()
    assert unsuit["status"] == "unsuitable"


def test_fcff_dcf_hand_calculated_conventions_roic_wacc_and_sensitivity(
    client: TestClient,
) -> None:
    company_id, _, src, ret, norm = _seed_issuer_security_and_provenance(
        client, "DCF Op Co", sector="Manufacturing", symbol="DCFOP", isin="INE001A01005"
    )
    _add_period(
        client,
        company_id,
        src,
        ret,
        norm,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "1000.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "ebit",
                "original_label": "EBIT",
                "reported_value": "200.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_debt",
                "original_label": "Debt",
                "reported_value": "200.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "cash_and_equivalents",
                "original_label": "Cash",
                "reported_value": "50.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "closing_diluted_shares",
                "original_label": "Closing Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
        ],
    )

    base_assump = {
        "forecast_years": 3,
        "revenue_growth_rates": ["0.10", "0.10", "0.10"],
        "ebit_margins": ["0.20", "0.20", "0.20"],
        "tax_rate": "0.25",
        "reinvestment_rates": ["0.30", "0.30", "0.30"],
        "equity_weight": "0.80",
        "debt_weight": "0.20",
        "cost_of_equity": "0.13125",
        "pre_tax_cost_of_debt": "0.10",
        "terminal_growth_rate": "0.04",
        "terminal_roic": "0.1333",
        "discounting_convention": "end_of_year",
    }

    # 1. End-of-Year ADR Example 3a
    eoy = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "fcff_dcf", "valuation_date": "2026-06-01", "assumptions": base_assump},
    ).json()
    assert eoy["status"] == "calculated"
    assert Decimal(eoy["enterprise_value"]) == Decimal("1597.0564")
    assert Decimal(eoy["equity_value"]) == Decimal("1447.0564")
    assert Decimal(eoy["intrinsic_value_per_share"]) == Decimal("144.7056")
    assert len(eoy["sensitivity_json"]) == 25
    # Verify sensitivity derived scenario reinvestment rate: g=0.05 / roic=0.1333
    assert any(
        Decimal(s["terminal_growth_rate"]) == Decimal("0.05") and s["status"] == "calculated"
        for s in eoy["sensitivity_json"]
    )

    # 2. Consistent Mid-Year ADR Example 3a
    mid_assump = {**base_assump, "discounting_convention": "mid_year"}
    mid = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "fcff_dcf", "valuation_date": "2026-06-01", "assumptions": mid_assump},
    ).json()
    assert mid["status"] == "calculated"
    assert Decimal(mid["enterprise_value"]) == Decimal("1690.1656")
    assert Decimal(mid["equity_value"]) == Decimal("1540.1656")
    assert Decimal(mid["intrinsic_value_per_share"]) == Decimal("154.0166")

    # 3. Zero growth + valid positive ROIC (ADR Example 3b)
    zg_assump = {
        **base_assump,
        "reinvestment_rates": ["0.30", "0.30", "0.00"],
        "terminal_growth_rate": "0.00",
        "terminal_roic": "0.12",
    }
    zg = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "fcff_dcf", "valuation_date": "2026-06-01", "assumptions": zg_assump},
    ).json()
    assert zg["status"] == "calculated"
    assert Decimal(zg["enterprise_value"]) == Decimal("1530.7398")

    # 4. Invalid terminal_roic = 0 even with g_inf = 0 (ADR Example 3c)
    bad_roic = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={
            "method_id": "fcff_dcf",
            "valuation_date": "2026-06-01",
            "assumptions": {**zg_assump, "terminal_roic": "0.00"},
        },
    ).json()
    assert bad_roic["status"] == "not_calculable"

    # 5. Exclusive WACC: supplying both wacc and components -> not_calculable
    both_wacc = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={
            "method_id": "fcff_dcf",
            "valuation_date": "2026-06-01",
            "assumptions": {**base_assump, "wacc": "0.12"},
        },
    ).json()
    assert both_wacc["status"] == "not_calculable"

    # 6. Append-only history preserves all 5 runs
    hist = client.get(f"/api/v1/valuations/companies/{company_id}/history").json()
    assert len(hist) == 5
    single = client.get(f"/api/v1/valuations/{eoy['id']}").json()
    assert single["id"] == eoy["id"]


def test_residual_income_and_t10_quality_blocking(
    client: TestClient,
    db_session: Session,
) -> None:
    bank_id, _, src, ret, norm = _seed_issuer_security_and_provenance(
        client, "RI Bank", sector="Banking", symbol="RIBNK", isin="INE001A01006"
    )
    period_id = _add_period(
        client,
        bank_id,
        src,
        ret,
        norm,
        items=[
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "1000.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "closing_diluted_shares",
                "original_label": "Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "gross_npa",
                "original_label": "GNPA",
                "reported_value": "1.80",
                "unit": "percentage",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "net_npa",
                "original_label": "NNPA",
                "reported_value": "0.40",
                "unit": "percentage",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "capital_adequacy_ratio",
                "original_label": "CRAR",
                "reported_value": "17.20",
                "unit": "percentage",
            },
        ],
    )

    ri_assump = {
        "cost_of_equity": "0.14",
        "forecast_years": 3,
        "forecast_roes": ["0.18", "0.18", "0.18"],
        "payout_ratios": ["0.25", "0.25", "0.25"],
        "terminal_persistence": "0.50",
    }
    ri = client.post(
        f"/api/v1/valuations/companies/{bank_id}/calculate",
        json={
            "method_id": "residual_income",
            "valuation_date": "2026-06-01",
            "assumptions": ri_assump,
        },
    ).json()
    assert ri["status"] == "calculated"
    assert ri["suitability_tier"] == "eligible"
    assert Decimal(ri["equity_value"]) == Decimal("1131.9745")
    assert Decimal(ri["intrinsic_value_per_share"]) == Decimal("113.1975")

    # T10 balance sheet identity failure -> blocked_by_quality
    db_session.add(
        ValidationResult(
            entity_type="financial_period",
            entity_id=UUID(period_id),
            company_id=UUID(bank_id),
            financial_period_id=UUID(period_id),
            rule_id="FIN_BS_ACCOUNTING_IDENTITY",
            rule_set_id="fin_quality.v1",
            severity="error",
            status="failed",
            explanation="Assets != Equity + Liabilities",
        )
    )
    db_session.commit()
    blocked = client.post(
        f"/api/v1/valuations/companies/{bank_id}/calculate",
        json={
            "method_id": "residual_income",
            "valuation_date": "2026-06-01",
            "assumptions": ri_assump,
        },
    ).json()
    assert blocked["status"] == "blocked_by_quality"


def test_alembic_0013_upgrade_and_downgrade_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    db_file = tmp_path / "alembic_t15.db"
    monkeypatch.setenv("EQUITYINTEL_DATABASE_URL", f"sqlite:///{db_file}")
    get_settings.cache_clear()
    try:
        backend_dir = Path(__file__).resolve().parents[1]
        cfg = Config(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "migrations"))

        command.upgrade(cfg, "head")
        engine = create_db_engine(f"sqlite:///{db_file}")
        assert "valuation_runs" in inspect(engine).get_table_names()
        engine.dispose()

        command.downgrade(cfg, "base")
        engine = create_db_engine(f"sqlite:///{db_file}")
        assert "valuation_runs" not in inspect(engine).get_table_names()
        engine.dispose()
    finally:
        get_settings.cache_clear()


def test_dcf_and_residual_income_t08_split_alignment_and_unverified_block(
    client: TestClient,
    db_session: Session,
) -> None:
    # 1. Operating company FCFF DCF with post-period 2-for-1 split
    op_id, op_sec, src, ret, norm = _seed_issuer_security_and_provenance(
        client, "DCF Split Co", sector="Manufacturing", symbol="DCFSPL", isin="INE001A01007"
    )
    _add_period(
        client,
        op_id,
        src,
        ret,
        norm,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "1000.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "ebit",
                "original_label": "EBIT",
                "reported_value": "200.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_debt",
                "original_label": "Debt",
                "reported_value": "200.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "cash_and_equivalents",
                "original_label": "Cash",
                "reported_value": "50.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "closing_diluted_shares",
                "original_label": "Closing Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
        ],
    )
    dcf_assump = {
        "forecast_years": 3,
        "revenue_growth_rates": ["0.10", "0.10", "0.10"],
        "ebit_margins": ["0.20", "0.20", "0.20"],
        "tax_rate": "0.25",
        "reinvestment_rates": ["0.30", "0.30", "0.30"],
        "wacc": "0.12",
        "terminal_growth_rate": "0.04",
        "terminal_roic": "0.1333",
    }
    split_op = CorporateAction(
        security_id=UUID(op_sec),
        exchange="NSE",
        action_type="SPLIT",
        ex_date=date(2026, 5, 10),
        ratio_numerator=Decimal("2"),
        ratio_denominator=Decimal("1"),
        currency="INR",
        unit="SHARES_RATIO",
        verification_status="verified",
        data_source_id=UUID(src),
        retrieval_id=UUID(ret),
        normalized_record_id=UUID(norm),
    )
    db_session.add(split_op)
    db_session.commit()

    dcf_res = client.post(
        f"/api/v1/valuations/companies/{op_id}/calculate",
        json={"method_id": "fcff_dcf", "valuation_date": "2026-06-01", "assumptions": dcf_assump},
    ).json()
    assert dcf_res["status"] == "calculated"
    # Total EV and Equity Value remain unchanged while per-share halves from 144.7056 to 72.3528
    assert Decimal(dcf_res["enterprise_value"]) == Decimal("1597.0564")
    assert Decimal(dcf_res["equity_value"]) == Decimal("1447.0564")
    assert Decimal(dcf_res["intrinsic_value_per_share"]) == Decimal("72.3528")
    assert Decimal(dcf_res["derived_metrics_json"]["cum_split_bonus_factor"]) == Decimal("0.5")
    assert Decimal(dcf_res["derived_metrics_json"]["original_closing_diluted_shares"]) == Decimal(
        "10.00"
    )
    assert Decimal(dcf_res["derived_metrics_json"]["closing_diluted_shares_aligned"]) == Decimal(
        "20.00"
    )

    # Unverified split blocks per-share calculation
    split_op.verification_status = "unverified"
    db_session.commit()
    dcf_blocked = client.post(
        f"/api/v1/valuations/companies/{op_id}/calculate",
        json={"method_id": "fcff_dcf", "valuation_date": "2026-06-01", "assumptions": dcf_assump},
    ).json()
    assert dcf_blocked["status"] == "blocked_by_quality"

    # 2. Lender Residual Income with post-period 2-for-1 split
    bank_id, bank_sec, b_src, b_ret, b_norm = _seed_issuer_security_and_provenance(
        client, "RI Split Bank", sector="Banking", symbol="RISPL", isin="INE001A01008"
    )
    _add_period(
        client,
        bank_id,
        b_src,
        b_ret,
        b_norm,
        items=[
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "1000.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "closing_diluted_shares",
                "original_label": "Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "gross_npa",
                "original_label": "GNPA",
                "reported_value": "1.80",
                "unit": "percentage",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "net_npa",
                "original_label": "NNPA",
                "reported_value": "0.40",
                "unit": "percentage",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "capital_adequacy_ratio",
                "original_label": "CRAR",
                "reported_value": "17.20",
                "unit": "percentage",
            },
        ],
    )
    db_session.add(
        CorporateAction(
            security_id=UUID(bank_sec),
            exchange="NSE",
            action_type="SPLIT",
            ex_date=date(2026, 5, 10),
            ratio_numerator=Decimal("2"),
            ratio_denominator=Decimal("1"),
            currency="INR",
            unit="SHARES_RATIO",
            verification_status="verified",
            data_source_id=UUID(b_src),
            retrieval_id=UUID(b_ret),
            normalized_record_id=UUID(b_norm),
        )
    )
    db_session.commit()
    ri_res = client.post(
        f"/api/v1/valuations/companies/{bank_id}/calculate",
        json={
            "method_id": "residual_income",
            "valuation_date": "2026-06-01",
            "assumptions": {
                "cost_of_equity": "0.14",
                "forecast_years": 3,
                "forecast_roes": ["0.18", "0.18", "0.18"],
                "payout_ratios": ["0.25", "0.25", "0.25"],
                "terminal_persistence": "0.50",
            },
        },
    ).json()
    assert ri_res["status"] == "calculated"
    assert Decimal(ri_res["equity_value"]) == Decimal("1131.9745")
    assert Decimal(ri_res["intrinsic_value_per_share"]) == Decimal("56.5987")
    assert Decimal(ri_res["derived_metrics_json"]["closing_diluted_shares_aligned"]) == Decimal(
        "20.00"
    )


def test_t10_validation_completeness_and_non_blocking_warnings(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, sec_id, src, ret, norm = _seed_issuer_security_and_provenance(
        client, "T10 Gate Co", sector="Manufacturing", symbol="T10GT", isin="INE001A01009"
    )
    period_id = _add_period(
        client,
        company_id,
        src,
        ret,
        norm,
        validate=False,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "100.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
        ],
    )
    _add_price(db_session, sec_id, src, ret, norm, date(2026, 6, 1), "150.00")

    # 1. No validation results -> insufficient_data
    no_val = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-06-01", "security_id": sec_id},
    ).json()
    assert no_val["status"] == "insufficient_data"
    assert "quality.PRV_RETRIEVAL_STATUS" in no_val["missing_inputs_json"]
    assert len(no_val["validation_refs_json"]["missing_required_rules"]) == 4

    # 2. Partial required validation results -> insufficient_data
    db_session.add(
        ValidationResult(
            entity_type="financial_period",
            entity_id=UUID(period_id),
            company_id=UUID(company_id),
            financial_period_id=UUID(period_id),
            rule_id="PRV_RETRIEVAL_STATUS",
            rule_set_id="fin_quality.v1",
            severity="info",
            status="passed",
            explanation="Retrieval ok.",
        )
    )
    db_session.commit()
    partial_val = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-06-01", "security_id": sec_id},
    ).json()
    assert partial_val["status"] == "insufficient_data"
    assert "PRV_RETRIEVAL_STATUS" not in partial_val["validation_refs_json"][
        "missing_required_rules"
    ]
    assert "FIN_IS_TOTAL_INCOME" in partial_val["validation_refs_json"]["missing_required_rules"]

    # 3. Run full T10 validation (all required rules evaluated) + add non-blocking warning
    client.post(f"/api/v1/quality/financial-periods/{period_id}/validate")
    db_session.add(
        ValidationResult(
            entity_type="financial_period",
            entity_id=UUID(period_id),
            company_id=UUID(company_id),
            financial_period_id=UUID(period_id),
            rule_id="STR_PERIOD_DURATION",
            rule_set_id="fin_quality.v1",
            severity="warning",
            status="failed",
            explanation="Non-standard fiscal calendar length.",
        )
    )
    db_session.commit()

    ok_warn = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-06-01", "security_id": sec_id},
    ).json()
    assert ok_warn["status"] == "calculated"
    assert Decimal(ok_warn["multiple_value"]) == Decimal("15.000000")
    assert any("STR_PERIOD_DURATION" in w for w in ok_warn["warnings_json"])

    # 4. Blocking rule failed -> blocked_by_quality
    db_session.add(
        ValidationResult(
            entity_type="financial_period",
            entity_id=UUID(period_id),
            company_id=UUID(company_id),
            financial_period_id=UUID(period_id),
            rule_id="FIN_IS_TOTAL_INCOME",
            rule_set_id="fin_quality.v1",
            severity="error",
            status="failed",
            explanation="Total income mismatch.",
        )
    )
    db_session.commit()
    blocked = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-06-01", "security_id": sec_id},
    ).json()
    assert blocked["status"] == "blocked_by_quality"


def test_pe_zero_and_negative_diluted_shares_validation(
    client: TestClient,
    db_session: Session,
) -> None:
    for label, shares_val, isin in (
        ("ZeroShares", "0.00", "INE001A01010"),
        ("NegShares", "-5.00", "INE001A01011"),
    ):
        cid, sid, src, ret, norm = _seed_issuer_security_and_provenance(
            client, label, sector="Manufacturing", symbol=label.upper(), isin=isin
        )
        _add_period(
            client,
            cid,
            src,
            ret,
            norm,
            items=[
                {
                    "statement_type": "income_statement",
                    "metric_key": "profit_after_tax",
                    "original_label": "PAT",
                    "reported_value": "100.00",
                    "unit": "crores",
                },
                {
                    "statement_type": "income_statement",
                    "metric_key": "weighted_average_diluted_shares",
                    "original_label": "Shares",
                    "reported_value": shares_val,
                    "unit": "crores",
                },
            ],
        )
        _add_price(db_session, sid, src, ret, norm, date(2026, 6, 1), "100.00")
        res = client.post(
            f"/api/v1/valuations/companies/{cid}/calculate",
            json={"method_id": "pe", "valuation_date": "2026-06-01", "security_id": sid},
        ).json()
        assert res["status"] == "not_calculable"


def test_t10_validation_scope_filtering(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, sec_id, src, ret, norm = _seed_issuer_security_and_provenance(
        client, "Scope Co", sector="Manufacturing", symbol="SCOPE", isin="INE001A01012"
    )
    other_company_id, _, _, _, _ = _seed_issuer_security_and_provenance(
        client, "Other Co", sector="Manufacturing", symbol="OTHER", isin="INE001A01013"
    )
    period_id = _add_period(
        client,
        company_id,
        src,
        ret,
        norm,
        validate=False,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "100.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
        ],
    )
    _add_price(db_session, sec_id, src, ret, norm, date(2026, 6, 1), "200.00")

    required = (
        "PRV_RETRIEVAL_STATUS",
        "PRV_LICENSING_STATUS",
        "FIN_IS_TOTAL_INCOME",
        "FIN_IS_PROFIT_BEFORE_TAX",
    )
    # 1. Rules from another rule_set_id, company entity_type, or other company_id are ignored
    for rule_id in required:
        db_session.add(
            ValidationResult(
                entity_type="financial_period",
                entity_id=UUID(period_id),
                company_id=UUID(company_id),
                financial_period_id=UUID(period_id),
                rule_id=rule_id,
                rule_set_id="other_ruleset.v1",
                severity="info",
                status="passed",
                explanation="Wrong rule set.",
            )
        )
        db_session.add(
            ValidationResult(
                entity_type="company",
                entity_id=UUID(company_id),
                company_id=UUID(company_id),
                financial_period_id=UUID(period_id),
                rule_id=rule_id,
                rule_set_id="fin_quality.v1",
                severity="info",
                status="passed",
                explanation="Wrong entity type.",
            )
        )
        db_session.add(
            ValidationResult(
                entity_type="financial_period",
                entity_id=UUID(period_id),
                company_id=UUID(other_company_id),
                financial_period_id=UUID(period_id),
                rule_id=rule_id,
                rule_set_id="fin_quality.v1",
                severity="info",
                status="passed",
                explanation="Wrong company.",
            )
        )
    db_session.commit()

    unscoped = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-06-01", "security_id": sec_id},
    ).json()
    assert unscoped["status"] == "insufficient_data"
    assert unscoped["validation_refs_json"]["rules"] == []
    assert set(unscoped["validation_refs_json"]["missing_required_rules"]) == set(required)

    # 2. Exact fin_quality.v1 financial_period results satisfy completeness
    client.post(f"/api/v1/quality/financial-periods/{period_id}/validate")
    ok = client.post(
        f"/api/v1/valuations/companies/{company_id}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-06-01", "security_id": sec_id},
    ).json()
    assert ok["status"] == "calculated"
    assert Decimal(ok["multiple_value"]) == Decimal("20.000000")
    assert ok["validation_refs_json"]["missing_required_rules"] == []
