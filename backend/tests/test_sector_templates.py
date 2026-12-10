"""Deterministic tests for T14 sector templates, audit history, and suitability."""

from collections.abc import Generator
from datetime import date
from pathlib import Path
from uuid import UUID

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
from app.quality.models import ValidationResult
from app.sector_templates import service as st_service
from app.sector_templates.models import SectorTemplateAssignment


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_sector_templates.db"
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


def _seed_company_and_provenance(
    client: TestClient,
    name: str,
    *,
    sector: str | None = None,
    industry: str | None = None,
) -> tuple[str, str, str, str]:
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
    return company_id, source_id, ret["id"], norm["id"]


def _create_period(
    client: TestClient,
    company_id: str,
    source_id: str,
    ret_id: str,
    norm_id: str,
    line_items: list[dict[str, object]],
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
            "published_at": "2026-05-15T10:00:00Z",
            "currency": "INR",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    )
    assert resp.status_code == 201, resp.text
    period_id = resp.json()["id"]
    if line_items:
        items_payload = [
            {
                "statement_type": item["statement_type"],
                "metric_key": item["metric_key"],
                "original_label": item["reported_label"],
                "reported_value": item["reported_value"],
                "unit": item["unit"],
            }
            for item in line_items
        ]
        items_resp = client.post(
            f"/api/v1/financials/periods/{period_id}/line-items",
            json={"items": items_payload},
        )
        assert items_resp.status_code == 201, items_resp.text
    return period_id


def test_template_catalogue_endpoints_and_definitions(client: TestClient) -> None:
    list_resp = client.get("/api/v1/sector-templates")
    assert list_resp.status_code == 200
    templates = list_resp.json()
    assert [t["template_id"] for t in templates] == [
        "non_financial_operating_company",
        "lender_nbfc",
    ]

    op_resp = client.get("/api/v1/sector-templates/non_financial_operating_company")
    assert op_resp.status_code == 200
    op = op_resp.json()
    assert op["definition_version"] == "sector_templates.v1"
    assert op["revision"] == "1.0.0"
    assert "revenue_from_operations" in op["required_metrics"]
    assert "free_cash_flow" in op["optional_metrics"]
    assert "net_interest_income" in op["inapplicable_metrics"]
    assert {m["method_id"]: m["suitability"] for m in op["supported_valuation_methods"]} == {
        "fcff_dcf": "eligible",
        "ev_ebitda": "eligible",
        "pe": "eligible",
    }
    assert {m["method_id"]: m["suitability"] for m in op["restricted_valuation_methods"]} == {
        "pb": "secondary",
        "ddm": "limited",
        "residual_income": "secondary",
    }

    lender_resp = client.get("/api/v1/sector-templates/lender_nbfc")
    assert lender_resp.status_code == 200
    lender = lender_resp.json()
    assert "net_interest_income" in lender["required_metrics"]
    assert "gross_npa" in lender["required_metrics"]
    assert "deposit_growth" in lender["optional_metrics"]
    assert "ebitda" in lender["inapplicable_metrics"]
    assert "gross_profit" in lender["inapplicable_metrics"]
    assert {m["method_id"]: m["suitability"] for m in lender["supported_valuation_methods"]} == {
        "pb": "primary",
        "residual_income": "eligible",
    }
    assert {m["method_id"]: m["suitability"] for m in lender["restricted_valuation_methods"]} == {
        "ddm": "limited",
        "pe": "secondary",
        "fcff_dcf": "unsuitable",
        "ev_ebitda": "unsuitable",
    }

    bad_resp = client.get("/api/v1/sector-templates/oil_and_gas")
    assert bad_resp.status_code == 422
    assert "Unsupported sector template_id" in bad_resp.json()["detail"]


def test_operating_company_applicability_missing_and_quality_blocking(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_provenance(
        client, "Operating Co", sector="Manufacturing"
    )
    period_id = _create_period(
        client,
        company_id,
        source_id,
        ret_id,
        norm_id,
        line_items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "reported_label": "Revenue",
                "reported_value": "1000.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "ebit",
                "reported_label": "EBIT",
                "reported_value": "180.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "reported_label": "PAT",
                "reported_value": "120.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "reported_label": "Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "reported_label": "Total Assets",
                "reported_value": "800.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "reported_label": "Total Equity",
                "reported_value": "500.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_debt",
                "reported_label": "Total Debt",
                "reported_value": "200.00",
                "unit": "crores",
            },
            # operating_cash_flow intentionally omitted to test missing required data
        ],
    )

    resp = client.get(f"/api/v1/sector-templates/companies/{company_id}/suitability")
    assert resp.status_code == 200, resp.text
    report = resp.json()
    assert report["resolution_status"] == "resolved"
    assert report["resolution_source"] == "exact_classification"
    assert report["template_id"] == "non_financial_operating_company"

    # Missing required metric stays unavailable (not 0) and blocks fcff_dcf readiness
    assert "operating_cash_flow" in report["missing_required_inputs"]
    inapp_map = {m["metric_id"]: m for m in report["inapplicable_metrics"]}
    assert inapp_map["net_interest_income"]["availability_status"] == "inapplicable"
    assert inapp_map["gross_npa"]["availability_status"] == "inapplicable"

    supported = {m["method_id"]: m for m in report["supported_valuation_methods"]}
    assert supported["pe"]["suitability"] == "eligible"
    assert supported["pe"]["readiness_status"] == "data_available"
    assert supported["fcff_dcf"]["suitability"] == "eligible"
    assert supported["fcff_dcf"]["readiness_status"] == "insufficient_data"
    assert "operating_cash_flow" in supported["fcff_dcf"]["missing_required_metrics"]
    assert supported["ev_ebitda"]["readiness_status"] == "insufficient_data"
    assert "ebitda" in supported["ev_ebitda"]["missing_required_metrics"]

    # Inject a T10 failed balance-sheet quality check and verify blocking
    db_session.add(
        ValidationResult(
            entity_type="financial_period",
            entity_id=UUID(period_id),
            company_id=UUID(company_id),
            financial_period_id=UUID(period_id),
            rule_id="FIN_BS_ACCOUNTING_IDENTITY",
            rule_set_id="fin_quality.v1",
            severity="error",
            status="failed",
            explanation="Balance sheet does not balance.",
        )
    )
    db_session.commit()

    blocked_resp = client.get(f"/api/v1/sector-templates/companies/{company_id}/suitability")
    assert blocked_resp.status_code == 200
    blocked = blocked_resp.json()
    assert "total_assets" in blocked["blocked_metrics"]
    assert "roe" in blocked["blocked_metrics"]
    # Inapplicable metrics remain inapplicable even when T10 quality fails
    inapp_after = {m["metric_id"]: m for m in blocked["inapplicable_metrics"]}
    assert inapp_after["net_interest_income"]["availability_status"] == "inapplicable"
    restricted_after = {m["method_id"]: m for m in blocked["restricted_valuation_methods"]}
    assert restricted_after["pb"]["readiness_status"] == "blocked_by_quality"
    assert "total_equity" in restricted_after["pb"]["blocked_required_metrics"]


def test_lender_nbfc_suitability_and_dcf_ev_ebitda_restrictions(client: TestClient) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_provenance(
        client, "Lender Corp", sector="Financial Services", industry="Banking"
    )
    _create_period(
        client,
        company_id,
        source_id,
        ret_id,
        norm_id,
        line_items=[
            {
                "statement_type": "income_statement",
                "metric_key": "net_interest_income",
                "reported_label": "NII",
                "reported_value": "450.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "reported_label": "PAT",
                "reported_value": "150.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "reported_label": "Shares",
                "reported_value": "20.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "reported_label": "Total Assets",
                "reported_value": "12000.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "reported_label": "Total Equity",
                "reported_value": "1500.00",
                "unit": "crores",
            },
            # gross_npa, net_npa, capital_adequacy_ratio omitted -> must remain unavailable
        ],
    )

    resp = client.get(f"/api/v1/sector-templates/companies/{company_id}/suitability")
    assert resp.status_code == 200, resp.text
    report = resp.json()
    assert report["template_id"] == "lender_nbfc"
    assert "gross_npa" in report["missing_required_inputs"]
    assert "net_npa" in report["missing_required_inputs"]
    assert "capital_adequacy_ratio" in report["missing_required_inputs"]

    # Operating-only metrics are explicitly inapplicable, not unavailable
    inapp = {m["metric_id"]: m for m in report["inapplicable_metrics"]}
    assert inapp["ebitda"]["availability_status"] == "inapplicable"
    assert inapp["inventories"]["availability_status"] == "inapplicable"
    assert inapp["free_cash_flow"]["availability_status"] == "inapplicable"

    # Primary P/B is supported by template, but not ready until NPA/CRAR inputs exist
    supported = {m["method_id"]: m for m in report["supported_valuation_methods"]}
    assert supported["pb"]["suitability"] == "primary"
    assert supported["pb"]["readiness_status"] == "insufficient_data"
    assert "gross_npa" in supported["pb"]["missing_required_metrics"]
    assert supported["residual_income"]["suitability"] == "eligible"

    # FCFF DCF and EV/EBITDA are explicitly unsuitable with rationale & limitations
    unsuitable = {m["method_id"]: m for m in report["unsuitable_valuation_methods"]}
    assert set(unsuitable.keys()) == {"fcff_dcf", "ev_ebitda"}
    assert unsuitable["fcff_dcf"]["readiness_status"] == "unsuitable"
    assert "integral to the business model" in unsuitable["fcff_dcf"]["rationale"]
    assert unsuitable["ev_ebitda"]["readiness_status"] == "unsuitable"
    assert "EBITDA" in unsuitable["ev_ebitda"]["rationale"]


def test_unresolved_classification_and_assignment_audit_history(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, _, _, _ = _seed_company_and_provenance(
        client, "Ambiguous Holdings", sector="Conglomerate", industry="Diversified"
    )

    # Service-level resolution returns explicit unresolved without silent default
    resolution = st_service.resolve_company_template(db_session, UUID(company_id))
    assert resolution.status == "unresolved"
    assert resolution.template is None

    # Strict API endpoints return explicit 422 for unresolved classification
    assert client.get(
        f"/api/v1/sector-templates/companies/{company_id}/assignment"
    ).status_code == 422
    assert client.get(
        f"/api/v1/sector-templates/companies/{company_id}/suitability"
    ).status_code == 422

    # Non-strict suitability query explicitly returns unresolved payload
    unresolved_resp = client.get(
        f"/api/v1/sector-templates/companies/{company_id}/suitability?allow_unresolved=true"
    )
    assert unresolved_resp.status_code == 200
    assert unresolved_resp.json()["resolution_status"] == "unresolved"

    # Invalid template assignment is rejected with 422
    bad_assign = client.post(
        f"/api/v1/sector-templates/companies/{company_id}/assign",
        json={
            "template_id": "invalid_template",
            "assignment_reason": "Testing validation",
            "effective_date": "2026-04-01",
            "assigned_by": "analyst_1",
        },
    )
    assert bad_assign.status_code == 422

    # First valid assignment (after verified classification)
    assert (
        client.post(
            f"/api/v1/securities/companies/{company_id}/classification",
            json={
                "sector": "Manufacturing",
                "industry": "Industrials",
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-04-01",
            },
        ).status_code
        == 201
    )
    first_resp = client.post(
        f"/api/v1/sector-templates/companies/{company_id}/assign",
        json={
            "template_id": "non_financial_operating_company",
            "assignment_reason": "Primary manufacturing subsidiary",
            "effective_date": "2026-04-01",
            "assigned_by": "analyst_1",
            "assignment_source": "manual",
        },
    )
    assert first_resp.status_code == 201
    first = first_resp.json()
    assert first["previous_template_id"] is None
    assert first["is_current"] is True
    assert first["template_definition_version"] == "sector_templates.v1"

    # Reassignment preserves historical row and sets previous_template_id
    reclass_resp = client.post(
        f"/api/v1/securities/companies/{company_id}/classification",
        json={
            "sector": "Financial Services",
            "industry": "NBFC",
            "classification_source": "analyst_reviewed",
            "effective_date": date(2026, 10, 1).isoformat(),
            "auto_assign_template": True,
            "assigned_by": "risk_committee",
            "notes": "RBI NBFC license became core business",
        },
    )
    assert reclass_resp.status_code == 201
    second_resp = client.get(f"/api/v1/sector-templates/companies/{company_id}/assignment")
    assert second_resp.status_code == 200
    second = second_resp.json()
    assert second["previous_template_id"] == "non_financial_operating_company"
    assert second["is_current"] is True

    current_resp = client.get(f"/api/v1/sector-templates/companies/{company_id}/assignment")
    assert current_resp.status_code == 200
    assert current_resp.json()["id"] == second["id"]

    history_resp = client.get(f"/api/v1/sector-templates/companies/{company_id}/history")
    assert history_resp.status_code == 200
    history = history_resp.json()
    assert len(history) == 2
    assert history[0]["template_id"] == "lender_nbfc"
    assert history[0]["is_current"] is True
    assert history[1]["template_id"] == "non_financial_operating_company"
    assert history[1]["is_current"] is False


def test_alembic_upgrade_and_downgrade_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    db_file = tmp_path / "alembic_t14.db"
    monkeypatch.setenv("EQUITYINTEL_DATABASE_URL", f"sqlite:///{db_file}")
    get_settings.cache_clear()

    try:
        backend_dir = Path(__file__).resolve().parents[1]
        cfg = Config(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "migrations"))

        command.upgrade(cfg, "head")
        engine = create_db_engine(f"sqlite:///{db_file}")
        assert "sector_template_assignments" in inspect(engine).get_table_names()
        engine.dispose()

        command.downgrade(cfg, "base")
        engine = create_db_engine(f"sqlite:///{db_file}")
        assert "sector_template_assignments" not in inspect(engine).get_table_names()
        engine.dispose()
    finally:
        get_settings.cache_clear()


def test_required_metric_semantics_and_classification_controls(client: TestClient) -> None:
    # 1. Lender with NO financial data at all is still resolved to lender_nbfc,
    #    while P/B valuation is insufficient_data (3-tier distinction).
    lender_id, _, _, _ = _seed_company_and_provenance(
        client, "Zero Data Bank", sector="Banking", industry="Scheduled Commercial Bank"
    )
    resp = client.get(f"/api/v1/sector-templates/companies/{lender_id}/suitability")
    assert resp.status_code == 200
    data = resp.json()
    assert data["resolution_status"] == "resolved"
    assert data["template_id"] == "lender_nbfc"
    assert data["company_sector"] == "Banking"
    assert data["company_industry"] == "Scheduled Commercial Bank"
    req_map = {m["metric_id"]: m for m in data["required_metrics"]}
    assert req_map["roe"]["required_inputs"] == [
        "income_statement.profit_after_tax",
        "balance_sheet.total_equity",
    ]
    assert req_map["roe"]["missing_inputs"] == [
        "income_statement.profit_after_tax",
        "balance_sheet.total_equity",
    ]
    supported = {m["method_id"]: m for m in data["supported_valuation_methods"]}
    assert supported["pb"]["suitability"] == "primary"
    assert supported["pb"]["readiness_status"] == "insufficient_data"

    # 2. Fuzzy / substring classification never matches ("Manufactur" != "Manufacturing")
    fuzzy_id, _, _, _ = _seed_company_and_provenance(
        client, "Fuzzy Co", sector="Manufactur", industry="Bank"
    )
    assert (
        client.get(f"/api/v1/sector-templates/companies/{fuzzy_id}/suitability").status_code
        == 422
    )

    # 3. Conflicting sector and industry -> unresolved
    conflict_id, _, _, _ = _seed_company_and_provenance(
        client, "Conflict Co", sector="Banking", industry="Manufacturing"
    )
    assert (
        client.get(f"/api/v1/sector-templates/companies/{conflict_id}/suitability").status_code
        == 422
    )

    # 4. Explicit assignment overrides exact classification
    assert (
        client.post(
            f"/api/v1/securities/companies/{lender_id}/classification",
            json={
                "sector": "Information Technology",
                "industry": "IT Services",
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-04-01",
            },
        ).status_code
        == 201
    )
    override_resp = client.post(
        f"/api/v1/sector-templates/companies/{lender_id}/assign",
        json={
            "template_id": "non_financial_operating_company",
            "assignment_reason": "Override classification for test",
            "effective_date": "2026-04-01",
            "assigned_by": "reviewer",
        },
    )
    assert override_resp.status_code == 201
    after_override = client.get(
        f"/api/v1/sector-templates/companies/{lender_id}/suitability"
    ).json()
    assert after_override["resolution_source"] == "persisted_assignment"
    assert after_override["template_id"] == "non_financial_operating_company"


def test_quality_gating_across_domains_and_periods(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_provenance(
        client, "Multi Domain Co", sector="Manufacturing"
    )
    period_1_id = _create_period(
        client,
        company_id,
        source_id,
        ret_id,
        norm_id,
        line_items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "reported_label": "Revenue",
                "reported_value": "500.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "ebit",
                "reported_label": "EBIT",
                "reported_value": "80.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "reported_label": "Assets",
                "reported_value": "400.00",
                "unit": "crores",
            },
            {
                "statement_type": "cash_flow",
                "metric_key": "operating_cash_flow",
                "reported_label": "OCF",
                "reported_value": "90.00",
                "unit": "crores",
            },
        ],
    )

    # Income-statement failure blocks IS metrics, leaving BS and CF metrics available
    is_fail = ValidationResult(
        entity_type="financial_period",
        entity_id=UUID(period_1_id),
        company_id=UUID(company_id),
        financial_period_id=UUID(period_1_id),
        rule_id="FIN_IS_TOTAL_INCOME",
        rule_set_id="fin_quality.v1",
        severity="error",
        status="failed",
        explanation="Total income mismatch.",
    )
    db_session.add(is_fail)
    db_session.commit()

    r1 = client.get(
        f"/api/v1/sector-templates/companies/{company_id}/suitability"
        f"?financial_period_id={period_1_id}"
    ).json()
    m1 = {m["metric_id"]: m for m in r1["applicable_metrics"]}
    assert m1["revenue_from_operations"]["availability_status"] == "blocked_by_quality"
    assert m1["total_assets"]["availability_status"] == "available"
    assert m1["operating_cash_flow"]["availability_status"] == "available"

    # Replace with cash-flow failure: CF blocked, IS and BS available
    db_session.delete(is_fail)
    cf_fail = ValidationResult(
        entity_type="financial_period",
        entity_id=UUID(period_1_id),
        company_id=UUID(company_id),
        financial_period_id=UUID(period_1_id),
        rule_id="FIN_CF_NET_CHANGE",
        rule_set_id="fin_quality.v1",
        severity="error",
        status="failed",
        explanation="Cash flow reconciliation failed.",
    )
    db_session.add(cf_fail)
    db_session.commit()

    r2 = client.get(
        f"/api/v1/sector-templates/companies/{company_id}/suitability"
        f"?financial_period_id={period_1_id}"
    ).json()
    m2 = {m["metric_id"]: m for m in r2["applicable_metrics"]}
    assert m2["operating_cash_flow"]["availability_status"] == "blocked_by_quality"
    assert m2["revenue_from_operations"]["availability_status"] == "available"
    assert m2["total_assets"]["availability_status"] == "available"

    # Replace with provenance/licensing failure: ALL statement domains blocked
    db_session.delete(cf_fail)
    db_session.add(
        ValidationResult(
            entity_type="financial_period",
            entity_id=UUID(period_1_id),
            company_id=UUID(company_id),
            financial_period_id=UUID(period_1_id),
            rule_id="PRV_LICENSING_STATUS",
            rule_set_id="fin_quality.v1",
            severity="error",
            status="failed",
            explanation="Prohibited source licensing.",
        )
    )
    db_session.commit()

    r3 = client.get(
        f"/api/v1/sector-templates/companies/{company_id}/suitability"
        f"?financial_period_id={period_1_id}"
    ).json()
    m3 = {m["metric_id"]: m for m in r3["applicable_metrics"]}
    assert m3["revenue_from_operations"]["availability_status"] == "blocked_by_quality"
    assert m3["total_assets"]["availability_status"] == "blocked_by_quality"
    assert m3["operating_cash_flow"]["availability_status"] == "blocked_by_quality"


def test_assignment_history_backdating_as_of_date_uniqueness_and_immutability(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, _, _, _ = _seed_company_and_provenance(client, "History & Snapshot Co")

    # 1. Assign effective 2026-04-01
    assert (
        client.post(
            f"/api/v1/securities/companies/{company_id}/classification",
            json={
                "sector": "Information Technology",
                "industry": "IT Services",
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-04-01",
            },
        ).status_code
        == 201
    )
    r1 = client.post(
        f"/api/v1/sector-templates/companies/{company_id}/assign",
        json={
            "template_id": "non_financial_operating_company",
            "assignment_reason": "Initial operating assignment",
            "effective_date": "2026-04-01",
            "assigned_by": "analyst_1",
        },
    )
    assert r1.status_code == 201
    a1 = r1.json()
    assert a1["template_revision"] == "1.0.0"
    assert a1["template_snapshot_json"]["template_id"] == "non_financial_operating_company"

    # 2. Reassign effective 2026-10-01
    assert (
        client.post(
            f"/api/v1/securities/companies/{company_id}/classification",
            json={
                "sector": "Financial Services",
                "industry": "NBFC",
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-10-01",
            },
        ).status_code
        == 201
    )
    r2 = client.post(
        f"/api/v1/sector-templates/companies/{company_id}/assign",
        json={
            "template_id": "lender_nbfc",
            "assignment_reason": "Transitioned to NBFC",
            "effective_date": "2026-10-01",
            "assigned_by": "analyst_2",
        },
    )
    assert r2.status_code == 201

    # 3. Same-effective-date reassignment (2026-10-01 -> 2026-10-01) is allowed
    r3 = client.post(
        f"/api/v1/sector-templates/companies/{company_id}/assign",
        json={
            "template_id": "lender_nbfc",
            "assignment_reason": "Confirmed NBFC governance sign-off",
            "effective_date": "2026-10-01",
            "assigned_by": "committee",
        },
    )
    assert r3.status_code == 201
    assert r3.json()["previous_template_id"] == "lender_nbfc"

    # 4. Backdated assignment (2026-07-01 < 2026-10-01) is rejected with 422
    backdated = client.post(
        f"/api/v1/sector-templates/companies/{company_id}/assign",
        json={
            "template_id": "lender_nbfc",
            "assignment_reason": "Backdated attempt",
            "effective_date": "2026-07-01",
            "assigned_by": "analyst_1",
        },
    )
    assert backdated.status_code == 422
    assert "Backdated assignment" in backdated.json()["detail"]

    # 5. Historical template resolution as_of_date
    hist_op = client.get(
        f"/api/v1/sector-templates/companies/{company_id}/suitability?as_of_date=2026-06-01"
    )
    assert hist_op.status_code == 200
    assert hist_op.json()["template_id"] == "non_financial_operating_company"

    hist_lender = client.get(
        f"/api/v1/sector-templates/companies/{company_id}/assignment?as_of_date=2026-10-01"
    )
    assert hist_lender.status_code == 200
    assert hist_lender.json()["template_id"] == "lender_nbfc"

    pre_history = client.get(
        f"/api/v1/sector-templates/companies/{company_id}/suitability?as_of_date=2026-01-01"
    )
    assert pre_history.status_code == 422

    # 6. Snapshot immutability: modifying historical snapshot keeps historical evaluation pinned
    first_row = db_session.get(SectorTemplateAssignment, UUID(a1["id"]))
    assert first_row is not None
    pinned = dict(first_row.template_snapshot_json)
    pinned["revision"] = "0.9.0-historical"
    pinned["required_metrics"] = ["revenue_from_operations"]
    first_row.template_snapshot_json = pinned
    db_session.commit()

    pinned_eval = client.get(
        f"/api/v1/sector-templates/companies/{company_id}/suitability?as_of_date=2026-06-01"
    ).json()
    assert pinned_eval["template_revision"] == "0.9.0-historical"
    assert [m["metric_id"] for m in pinned_eval["required_metrics"]] == ["revenue_from_operations"]

    # 7. Partial unique index prevents two is_current=True rows for the same company
    db_session.add(
        SectorTemplateAssignment(
            company_id=UUID(company_id),
            template_id="lender_nbfc",
            previous_template_id=None,
            template_definition_version="sector_templates.v1",
            template_revision="1.0.0",
            template_snapshot_json={},
            assignment_reason="Duplicate current attempt",
            effective_date=date(2026, 11, 1),
            assigned_by="test",
            assignment_source="manual",
            is_current=True,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
