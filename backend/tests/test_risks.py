"""Deterministic tests for T16 risk analysis and persistent risk register."""

from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.main import create_app
from app.market_data.models import MarketObservation
from app.quality.models import ValidationResult
from app.ratios.models import RatioResult
from app.risks.models import RiskRegisterEntry


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_risks.db"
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


def _seed_company_security_provenance(
    client: TestClient,
    name: str,
    *,
    sector: str | None,
    symbol: str,
    isin: str,
) -> tuple[str, str, str, str, str]:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": f"{name} Ltd",
            "common_name": name,
            "sector": sector,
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
            "provider_name": f"Filing Source {company_id[:8]}",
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
    validate: bool = True,
    calculate_ratios: bool = True,
) -> str:
    resp = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
            "fiscal_year": "FY2026",
            "reporting_frequency": "annual",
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
    if calculate_ratios:
        rr = client.post(f"/api/v1/ratios/financial-periods/{period_id}/calculate")
        assert rr.status_code == 200, rr.text
    return period_id


def _seed_market_drawdown_series(
    db: Session,
    sec_id: str,
    src_id: str,
    ret_id: str,
    norm_id: str,
    *,
    start_date: date,
    closes: list[str],
) -> None:
    for idx, c in enumerate(closes):
        p = Decimal(c)
        db.add(
            MarketObservation(
                security_id=UUID(sec_id),
                data_source_id=UUID(src_id),
                retrieval_id=UUID(ret_id),
                normalized_record_id=UUID(norm_id),
                trading_date=start_date + timedelta(days=idx),
                open=p,
                high=p,
                low=p,
                close=p,
                volume=50000,
                currency="INR",
                price_unit="INR_PER_SHARE",
                adjustment_policy="split_bonus_adjusted",
                retrieved_at=datetime.now(UTC),
            )
        )
    db.commit()


def test_operating_company_risk_assessment_stress_and_history(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Op Risk Co", sector="Manufacturing", symbol="OPRSK", isin="INE002A01001"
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
                "metric_key": "revenue_from_operations",
                "original_label": "Revenue",
                "reported_value": "1000.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "ebit",
                "original_label": "EBIT",
                "reported_value": "40.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "finance_costs",
                "original_label": "Interest",
                "reported_value": "30.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_debt",
                "original_label": "Debt",
                "reported_value": "500.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "200.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "current_assets",
                "original_label": "CA",
                "reported_value": "180.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "current_liabilities",
                "original_label": "CL",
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
                "statement_type": "cash_flow",
                "metric_key": "operating_cash_flow",
                "original_label": "OCF",
                "reported_value": "-20.00",
                "unit": "crores",
            },
        ],
    )
    # 20 bars with a 35% drawdown (200 -> 130)
    closes = ["200.00"] * 10 + ["130.00"] * 10
    _seed_market_drawdown_series(
        db_session, sid, src, ret, norm, start_date=date(2026, 5, 1), closes=closes
    )

    # Run 1: with explicit analyst governance (low likelihood, high impact) & stress assumptions
    r1 = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": sid,
            "governance_findings": [
                {
                    "title": "Related-party lease exposure",
                    "description": "Key plant leased from promoter entity.",
                    "likelihood": "low",
                    "impact": "high",
                    "source_reference": "Annual Report Note 38",
                }
            ],
            "stress_assumptions": [
                {
                    "stress_type": "revenue_decline",
                    "shock_value": "-0.15",
                    "rationale": "15% cyclical demand shock",
                },
                {
                    "stress_type": "higher_borrowing_costs",
                    "shock_value": "0.25",
                    "rationale": "25% interest expense increase",
                },
            ],
        },
    )
    assert r1.status_code == 201, r1.text
    d1 = r1.json()
    entries = {e["rule_id"]: e for e in d1["entries"]}

    # Operating rules assessed with exact boundaries
    assert entries["RISK_FIN_HIGH_LEVERAGE"]["assessment_status"] == "assessed"
    assert entries["RISK_FIN_HIGH_LEVERAGE"]["likelihood"] == "high"  # D/E = 2.5 > 2.0
    assert entries["RISK_FIN_LOW_INTEREST_COVERAGE"]["likelihood"] == "high"  # 40/30 = 1.33 < 1.5
    assert entries["RISK_FIN_CASH_FLOW_WEAKNESS"]["likelihood"] == "high"  # OCF = -20 <= 0
    assert entries["RISK_LIQ_WORKING_CAPITAL_PRESSURE"]["likelihood"] == "high"  # 180/200 = 0.9 < 1
    assert entries["RISK_BUS_MARGIN_COMPRESSION"]["likelihood"] == "medium"  # 4% < 5%
    assert entries["RISK_MKT_DRAWDOWN_AND_VOLATILITY"]["likelihood"] == "high"  # 35% >= 30%

    # Missing evidence remains missing_evidence (never false low risk)
    assert (
        entries["RISK_BUS_REVENUE_AND_EARNINGS_DECLINE"]["assessment_status"]
        == "missing_evidence"
    )
    assert entries["RISK_MAC_RATE_FX_COMMODITY"]["assessment_status"] == "missing_evidence"

    # Likelihood & impact independence preserved
    gov = entries["RISK_GOV_CONCENTRATION_AND_RELATED_PARTY"]
    assert gov["assessment_status"] == "assessed"
    assert gov["likelihood"] == "low"
    assert gov["impact"] == "high"
    assert gov["evidence_json"][0]["fact_type"] == "analyst_assumption"

    # Lender rules are strictly not_applicable
    assert entries["RISK_CRD_ASSET_QUALITY_NPA"]["assessment_status"] == "not_applicable"
    assert entries["RISK_CRD_CAPITAL_ADEQUACY"]["assessment_status"] == "not_applicable"

    # Provenance references populated
    assert entries["RISK_FIN_HIGH_LEVERAGE"]["provenance_refs_json"]["data_source_id"] == src

    # Decimal stress calculations verified
    stresses = {s["stress_type"]: s for s in d1["stress_results_json"]}
    assert Decimal(stresses["revenue_decline"]["stressed_value"]) == Decimal("850.0000")
    assert Decimal(stresses["higher_borrowing_costs"]["stressed_finance_costs"]) == Decimal(
        "37.5000"
    )
    assert Decimal(stresses["higher_borrowing_costs"]["stressed_interest_coverage"]) == Decimal(
        "1.0667"
    )

    # Run 2 preserves Run 1 in append-only history
    r2 = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-02", "security_id": sid},
    )
    assert r2.status_code == 201
    hist = client.get(f"/api/v1/risks/companies/{cid}/history").json()
    assert len(hist) == 2

    reg = client.get(
        f"/api/v1/risks/companies/{cid}/register?assessment_run_id={d1['id']}&likelihood=high"
    ).json()
    assert len(reg) >= 5
    single = client.get(f"/api/v1/risks/entries/{gov['id']}").json()
    assert single["rule_id"] == "RISK_GOV_CONCENTRATION_AND_RELATED_PARTY"


def test_lender_risk_assessment_and_t10_quality_blocking(
    client: TestClient,
    db_session: Session,
) -> None:
    bid, bsid, src, ret, norm = _seed_company_security_provenance(
        client, "Lender Risk Bank", sector="Banking", symbol="LRSK", isin="INE002A01002"
    )
    period_id = _add_period(
        client,
        bid,
        src,
        ret,
        norm,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "120.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Assets",
                "reported_value": "10000.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "gross_npa",
                "original_label": "GNPA",
                "reported_value": "5.50",
                "unit": "percentage",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "net_npa",
                "original_label": "NNPA",
                "reported_value": "1.20",
                "unit": "percentage",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "capital_adequacy_ratio",
                "original_label": "CRAR",
                "reported_value": "14.00",
                "unit": "percentage",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "provision_coverage_ratio",
                "original_label": "PCR",
                "reported_value": "75.00",
                "unit": "percentage",
            },
        ],
    )

    r1 = client.post(
        f"/api/v1/risks/companies/{bid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": bsid,
            "stress_assumptions": [
                {
                    "stress_type": "increased_credit_losses",
                    "shock_value": "1.00",
                    "rationale": "+100 bps net NPA stress",
                }
            ],
        },
    ).json()
    entries = {e["rule_id"]: e for e in r1["entries"]}

    assert entries["RISK_CRD_ASSET_QUALITY_NPA"]["likelihood"] == "high"  # GNPA 5.5 >= 5.0
    assert entries["RISK_CRD_CAPITAL_ADEQUACY"]["likelihood"] == "medium"  # CRAR 14.0 < 15.0
    assert entries["RISK_CRD_PROVISION_COVERAGE"]["likelihood"] == "low"  # PCR 75.0 >= 70.0
    assert entries["RISK_LIQ_LENDER_FUNDING_AND_ROA"]["likelihood"] == "low"  # ROA 1.2% >= 1.0%
    # Operating-only rules must be not_applicable for lenders
    assert entries["RISK_FIN_HIGH_LEVERAGE"]["assessment_status"] == "not_applicable"
    assert entries["RISK_LIQ_WORKING_CAPITAL_PRESSURE"]["assessment_status"] == "not_applicable"
    assert Decimal(r1["stress_results_json"][0]["stressed_net_npa"]) == Decimal("2.2000")

    # Inject T10 balance-sheet failure -> BS rules become unable_to_assess, governance risk = high
    db_session.add(
        ValidationResult(
            entity_type="financial_period",
            entity_id=UUID(period_id),
            company_id=UUID(bid),
            financial_period_id=UUID(period_id),
            rule_id="FIN_BS_ACCOUNTING_IDENTITY",
            rule_set_id="fin_quality.v1",
            severity="error",
            status="failed",
            explanation="Balance sheet mismatch.",
        )
    )
    db_session.commit()

    r2 = client.post(
        f"/api/v1/risks/companies/{bid}/assess",
        json={"assessment_date": "2026-06-02", "security_id": bsid},
    ).json()
    e2 = {e["rule_id"]: e for e in r2["entries"]}
    assert e2["RISK_CRD_ASSET_QUALITY_NPA"]["assessment_status"] == "unable_to_assess"
    assert e2["RISK_GOV_DISCLOSURE_AND_QUALITY"]["likelihood"] == "high"


def test_unresolved_company_duplicate_constraint_and_alembic_0014(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cid, _, _, _, _ = _seed_company_security_provenance(
        client, "Unresolved Risk Co", sector=None, symbol="UNRSK", isin="INE002A01003"
    )
    bad = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01"},
    )
    assert bad.status_code == 422
    assert client.get(f"/api/v1/risks/entries/{uuid4()}").status_code == 404

    # Classify and assign template, then verify duplicate (assessment_run_id, rule_id) rejected
    client.post(
        f"/api/v1/securities/companies/{cid}/classification",
        json={
            "sector": "Information Technology",
            "industry": "IT Services",
            "classification_source": "analyst_reviewed",
            "effective_date": "2026-04-01",
            "auto_assign_template": False,
        },
    )
    client.post(
        f"/api/v1/sector-templates/companies/{cid}/assign",
        json={
            "template_id": "non_financial_operating_company",
            "assignment_reason": "Test assignment",
            "effective_date": "2026-04-01",
        },
    )
    run = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01"},
    ).json()
    db_session.add(
        RiskRegisterEntry(
            assessment_run_id=UUID(run["id"]),
            company_id=UUID(cid),
            rule_id="RISK_FIN_HIGH_LEVERAGE",
            category="financial",
            title="Duplicate",
            description="Duplicate",
            sector_applicability="non_financial_operating_company",
            assessment_status="missing_evidence",
            likelihood="unknown",
            impact="unknown",
            evidence_json=[],
            provenance_refs_json={},
            monitoring_indicators_json=[],
            trigger_conditions="test",
            stress_assumptions_json=[],
            missing_evidence_json=[],
            rule_set_id="risk_register.v1",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Alembic 0014 upgrade & downgrade
    from app.config import get_settings

    db_file = tmp_path / "alembic_t16.db"
    monkeypatch.setenv("EQUITYINTEL_DATABASE_URL", f"sqlite:///{db_file}")
    get_settings.cache_clear()
    try:
        backend_dir = Path(__file__).resolve().parents[1]
        cfg = Config(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "migrations"))
        command.upgrade(cfg, "head")
        engine = create_db_engine(f"sqlite:///{db_file}")
        tables = inspect(engine).get_table_names()
        assert "risk_assessment_runs" in tables
        assert "risk_register_entries" in tables
        engine.dispose()

        command.downgrade(cfg, "base")
        engine = create_db_engine(f"sqlite:///{db_file}")
        tables_after = inspect(engine).get_table_names()
        assert "risk_assessment_runs" not in tables_after
        assert "risk_register_entries" not in tables_after
        engine.dispose()
    finally:
        get_settings.cache_clear()


def test_t10_coverage_completeness_scope_and_stress_gating(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Coverage Co", sector="Manufacturing", symbol="COVCO", isin="INE002A01004"
    )
    other_cid, _, _, _, _ = _seed_company_security_provenance(
        client, "Other Coverage Co", sector="Manufacturing", symbol="OTHCV", isin="INE002A01005"
    )
    period_id = _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        validate=False,
        calculate_ratios=False,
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
                "statement_type": "income_statement",
                "metric_key": "finance_costs",
                "original_label": "Interest",
                "reported_value": "20.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_debt",
                "original_label": "Debt",
                "reported_value": "100.00",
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

    # 1. No T10 records -> financial risks, governance quality, and stress tests cannot pass
    no_t10 = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": sid,
            "stress_assumptions": [
                {
                    "stress_type": "revenue_decline",
                    "shock_value": "-0.10",
                    "rationale": "Test incomplete T10 coverage",
                }
            ],
        },
    ).json()
    e_no = {e["rule_id"]: e for e in no_t10["entries"]}
    assert e_no["RISK_FIN_HIGH_LEVERAGE"]["assessment_status"] == "unable_to_assess"
    assert e_no["RISK_FIN_LOW_INTEREST_COVERAGE"]["assessment_status"] == "unable_to_assess"
    assert e_no["RISK_GOV_DISCLOSURE_AND_QUALITY"]["assessment_status"] == "unable_to_assess"
    assert e_no["RISK_GOV_DISCLOSURE_AND_QUALITY"]["likelihood"] == "unknown"
    assert no_t10["stress_results_json"][0]["status"] == "unable_to_assess"

    # 2. Wrong rule_set_id, entity_type='company', and other company_id do not satisfy coverage
    for r_id in (
        "PRV_RETRIEVAL_STATUS",
        "PRV_LICENSING_STATUS",
        "FIN_IS_TOTAL_INCOME",
        "FIN_IS_PROFIT_BEFORE_TAX",
        "FIN_BS_ACCOUNTING_IDENTITY",
    ):
        db_session.add(
            ValidationResult(
                entity_type="financial_period",
                entity_id=UUID(period_id),
                company_id=UUID(cid),
                financial_period_id=UUID(period_id),
                rule_id=r_id,
                rule_set_id="wrong_ruleset.v1",
                severity="info",
                status="passed",
                explanation="Wrong ruleset.",
            )
        )
        db_session.add(
            ValidationResult(
                entity_type="company",
                entity_id=UUID(cid),
                company_id=UUID(cid),
                financial_period_id=UUID(period_id),
                rule_id=r_id,
                rule_set_id="fin_quality.v1",
                severity="info",
                status="passed",
                explanation="Wrong entity.",
            )
        )
        db_session.add(
            ValidationResult(
                entity_type="financial_period",
                entity_id=UUID(period_id),
                company_id=UUID(other_cid),
                financial_period_id=UUID(period_id),
                rule_id=r_id,
                rule_set_id="fin_quality.v1",
                severity="info",
                status="passed",
                explanation="Wrong company.",
            )
        )
    db_session.commit()
    unscoped = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01", "security_id": sid},
    ).json()
    assert unscoped["validation_refs_json"]["evaluated_rules"] == []
    assert {e["rule_id"]: e for e in unscoped["entries"]}["RISK_FIN_HIGH_LEVERAGE"][
        "assessment_status"
    ] == "unable_to_assess"

    # 3. Partial valid coverage (IS rules + provenance present, BS rule missing)
    for r_id in (
        "PRV_RETRIEVAL_STATUS",
        "PRV_LICENSING_STATUS",
        "FIN_IS_TOTAL_INCOME",
        "FIN_IS_PROFIT_BEFORE_TAX",
    ):
        db_session.add(
            ValidationResult(
                entity_type="financial_period",
                entity_id=UUID(period_id),
                company_id=UUID(cid),
                financial_period_id=UUID(period_id),
                rule_id=r_id,
                rule_set_id="fin_quality.v1",
                severity="info",
                status="passed",
                explanation="Valid IS/PRV.",
            )
        )
    db_session.commit()
    client.post(f"/api/v1/ratios/financial-periods/{period_id}/calculate")

    partial = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": sid,
            "stress_assumptions": [
                {
                    "stress_type": "revenue_decline",
                    "shock_value": "-0.10",
                    "rationale": "IS domain covered",
                },
                {
                    "stress_type": "reduced_liquidity",
                    "shock_value": "-0.10",
                    "rationale": "BS domain missing coverage",
                },
            ],
        },
    ).json()
    e_part = {e["rule_id"]: e for e in partial["entries"]}
    assert e_part["RISK_FIN_LOW_INTEREST_COVERAGE"]["assessment_status"] == "assessed"
    assert e_part["RISK_FIN_HIGH_LEVERAGE"]["assessment_status"] == "unable_to_assess"
    assert e_part["RISK_GOV_DISCLOSURE_AND_QUALITY"]["assessment_status"] == "unable_to_assess"
    st_part = {s["stress_type"]: s for s in partial["stress_results_json"]}
    assert st_part["revenue_decline"]["status"] == "calculated"
    assert st_part["reduced_liquidity"]["status"] == "unable_to_assess"

    # 4. Complete coverage + non-blocking warning remains visible
    client.post(f"/api/v1/quality/financial-periods/{period_id}/validate")
    db_session.add(
        ValidationResult(
            entity_type="financial_period",
            entity_id=UUID(period_id),
            company_id=UUID(cid),
            financial_period_id=UUID(period_id),
            rule_id="STR_PERIOD_DURATION",
            rule_set_id="fin_quality.v1",
            severity="warning",
            status="failed",
            explanation="Non-standard period length.",
        )
    )
    db_session.commit()
    complete = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01", "security_id": sid},
    ).json()
    e_comp = {e["rule_id"]: e for e in complete["entries"]}
    assert e_comp["RISK_FIN_HIGH_LEVERAGE"]["assessment_status"] == "assessed"
    assert e_comp["RISK_GOV_DISCLOSURE_AND_QUALITY"]["assessment_status"] == "assessed"
    assert "STR_PERIOD_DURATION" in (
        e_comp["RISK_GOV_DISCLOSURE_AND_QUALITY"]["explanation"] or ""
    )


def test_t11_canonical_ratio_reuse_and_no_fallback(
    client: TestClient,
    db_session: Session,
) -> None:
    bid, bsid, src, ret, norm = _seed_company_security_provenance(
        client, "Canonical ROA Bank", sector="Banking", symbol="CANBK", isin="INE002A01006"
    )
    # Seed period with PAT=120, closing total_assets=10000 (closing ROA = 1.2% -> low risk)
    period_id = _add_period(
        client,
        bid,
        src,
        ret,
        norm,
        calculate_ratios=False,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "120.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Assets",
                "reported_value": "10000.00",
                "unit": "crores",
            },
        ],
    )

    # 1. Missing canonical T11 RatioResult -> missing_evidence (never falls back to PAT/assets)
    no_ratio = client.post(
        f"/api/v1/risks/companies/{bid}/assess",
        json={"assessment_date": "2026-06-01", "security_id": bsid},
    ).json()
    roa_missing = {e["rule_id"]: e for e in no_ratio["entries"]}["RISK_LIQ_LENDER_FUNDING_AND_ROA"]
    assert roa_missing["assessment_status"] == "missing_evidence"
    assert "ratio.roa" in roa_missing["missing_evidence_json"]

    # 2. Canonical T11 average-balance ROA = 0.004000 (0.4% -> high risk) overrides closing 1.2%
    db_session.add(
        RatioResult(
            company_id=UUID(bid),
            financial_period_id=UUID(period_id),
            ratio_id="roa",
            category="profitability",
            ratio_value=Decimal("0.004000"),
            status="calculated",
            calculation_method="average_balance",
            period_frequency="annual",
            reporting_basis="consolidated",
            currency="INR",
            unit="ratio",
            inputs_json={"profit_after_tax": "120.00", "avg_total_assets": "30000.00"},
            validation_refs_json={},
            catalogue_version="ratios.v1",
        )
    )
    db_session.commit()

    with_ratio = client.post(
        f"/api/v1/risks/companies/{bid}/assess",
        json={"assessment_date": "2026-06-01", "security_id": bsid},
    ).json()
    roa_entry = {e["rule_id"]: e for e in with_ratio["entries"]}["RISK_LIQ_LENDER_FUNDING_AND_ROA"]
    assert roa_entry["assessment_status"] == "assessed"
    assert roa_entry["likelihood"] == "high"
    assert roa_entry["evidence_json"][0]["source_kind"] == "t11"
    assert roa_entry["evidence_json"][0]["calculation_method"] == "average_balance"
    assert Decimal(roa_entry["evidence_json"][0]["value"]) == Decimal("0.004000")


def test_governance_coverage_precedence_with_errors_and_prohibited_licensing(
    client: TestClient,
    db_session: Session,
) -> None:
    from app.provenance.models import DataSource

    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Gov Precedence Co", sector="Manufacturing", symbol="GOVPR", isin="INE002A01007"
    )
    period_id = _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        validate=False,
        calculate_ratios=False,
        items=[],
    )

    # 1. Partial governance coverage + T10 error -> unable_to_assess (failure preserved in evidence)
    db_session.add(
        ValidationResult(
            entity_type="financial_period",
            entity_id=UUID(period_id),
            company_id=UUID(cid),
            financial_period_id=UUID(period_id),
            rule_id="FIN_IS_TOTAL_INCOME",
            rule_set_id="fin_quality.v1",
            severity="error",
            status="failed",
            explanation="Total income mismatch.",
        )
    )
    db_session.commit()

    part_err = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01", "security_id": sid},
    ).json()
    gov_part = {e["rule_id"]: e for e in part_err["entries"]}[
        "RISK_GOV_DISCLOSURE_AND_QUALITY"
    ]
    assert gov_part["assessment_status"] == "unable_to_assess"
    assert gov_part["likelihood"] == "unknown"
    assert gov_part["impact"] == "unknown"
    assert "quality.FIN_BS_ACCOUNTING_IDENTITY" in gov_part["missing_evidence_json"]
    assert gov_part["evidence_json"][0]["failed_rules"] == ["FIN_IS_TOTAL_INCOME"]

    # 2. Complete coverage + T10 error -> assessed, high/high
    client.post(f"/api/v1/quality/financial-periods/{period_id}/validate")
    db_session.add(
        ValidationResult(
            entity_type="financial_period",
            entity_id=UUID(period_id),
            company_id=UUID(cid),
            financial_period_id=UUID(period_id),
            rule_id="FIN_IS_TOTAL_INCOME",
            rule_set_id="fin_quality.v1",
            severity="error",
            status="failed",
            explanation="Total income mismatch.",
        )
    )
    db_session.commit()
    full_err = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01", "security_id": sid},
    ).json()
    gov_full = {e["rule_id"]: e for e in full_err["entries"]}[
        "RISK_GOV_DISCLOSURE_AND_QUALITY"
    ]
    assert gov_full["assessment_status"] == "assessed"
    assert gov_full["likelihood"] == "high"
    assert gov_full["impact"] == "high"

    # 3. Complete clean coverage + prohibited licensing -> assessed, high/high
    client.post(f"/api/v1/quality/financial-periods/{period_id}/validate")
    src_obj = db_session.get(DataSource, UUID(src))
    assert src_obj is not None
    src_obj.licensing_status = "prohibited"
    db_session.commit()
    prohib = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01", "security_id": sid},
    ).json()
    gov_proh = {e["rule_id"]: e for e in prohib["entries"]}[
        "RISK_GOV_DISCLOSURE_AND_QUALITY"
    ]
    assert gov_proh["assessment_status"] == "assessed"
    assert gov_proh["likelihood"] == "high"
    assert gov_proh["impact"] == "high"
