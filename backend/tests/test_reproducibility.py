"""Tests for T21 research run reproducibility, manifests, scenarios, and migration."""

from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.financials.models import FinancialPeriod
from app.main import create_app
from app.reports.models import ResearchReportRun
from app.reports.reproducibility import canonical_json, compute_reproducibility_hash
from app.valuations.models import ValuationRun


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_reproducibility.db"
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


def _seed_base_company(
    client: TestClient,
    db_session: Session,
    *,
    symbol: str = "REPRO",
    isin: str = "INE001R01001",
) -> dict[str, str]:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": f"{symbol} Industries Ltd",
            "common_name": symbol,
            "sector": "Manufacturing",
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
            "normalized_data_json": {"period_end": "2026-03-31"},
        },
    ).json()
    period = FinancialPeriod(
        id=uuid4(),
        company_id=UUID(company_id),
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
        fiscal_year="2025-26",
        reporting_frequency="annual",
        reporting_basis="consolidated",
        published_at=datetime(2026, 5, 10, 12, 0, tzinfo=UTC),
        currency="INR",
        data_source_id=UUID(source_id),
        retrieval_id=UUID(ret["id"]),
        normalized_record_id=UUID(norm["id"]),
    )
    db_session.add(period)
    db_session.commit()
    return {
        "company_id": company_id,
        "security_id": sec_id,
        "period_id": str(period.id),
    }


def _add_valuation(
    db_session: Session,
    *,
    company_id: str,
    security_id: str,
    period_id: str,
    assumptions: dict,
    formula_version: str = "valuation.v1",
    equity_value: Decimal = Decimal("1500.0000"),
) -> ValuationRun:
    val = ValuationRun(
        id=uuid4(),
        company_id=UUID(company_id),
        security_id=UUID(security_id),
        financial_period_id=UUID(period_id),
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        suitability_tier="primary",
        method_id="pe",
        formula_version=formula_version,
        valuation_date=date(2026, 6, 1),
        price_date=date(2026, 6, 1),
        period_end=date(2026, 3, 31),
        published_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
        adjustment_policy="unadjusted",
        currency="INR",
        status="calculated",
        equity_value=equity_value,
        intrinsic_value_per_share=Decimal("150.0000"),
        multiple_value=Decimal("15.000000"),
        reported_inputs_json={"eps": "10.00"},
        derived_metrics_json={"pe_ratio": "15.00"},
        assumptions_json=assumptions,
        assumption_hash=compute_reproducibility_hash(assumptions),
        outputs_json={"multiple_value": "15.000000"},
        missing_inputs_json=[],
        warnings_json=[],
        limitations_json=[],
        validation_refs_json={"evaluated": []},
        calculated_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
        created_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
    )
    db_session.add(val)
    db_session.commit()
    return val


def test_identical_inputs_produce_identical_hashes_and_exact_match(
    client: TestClient, db_session: Session
) -> None:
    ids = _seed_base_company(client, db_session)
    _add_valuation(
        db_session,
        company_id=ids["company_id"],
        security_id=ids["security_id"],
        period_id=ids["period_id"],
        assumptions={"target_pe": "15.50", "wacc": "0.115"},
    )
    body = {
        "as_of_date": "2026-06-15",
        "security_id": ids["security_id"],
        "analyst_notes": {"executive_summary": "Baseline note", "valuation": "PE check"},
    }
    r1 = client.post(f"/api/v1/reports/companies/{ids['company_id']}/generate", json=body)
    r2 = client.post(f"/api/v1/reports/companies/{ids['company_id']}/generate", json=body)
    assert r1.status_code == 201
    assert r2.status_code == 201
    d1, d2 = r1.json(), r2.json()
    assert d1["id"] != d2["id"]
    assert d1["reproducibility_hash"] is not None
    assert d1["reproducibility_hash"] == d2["reproducibility_hash"]
    assert d1["content_checksum"] == d2["content_checksum"]

    verify = client.get(
        f"/api/v1/reports/{d1['id']}/reproducibility",
        params={"compare_to": d2["id"]},
    )
    assert verify.status_code == 200
    assert verify.json()["status"] == "exact_match"
    assert verify.json()["manifest_valid"] is True


def test_json_key_ordering_and_timezone_normalization_do_not_change_hash(
    client: TestClient, db_session: Session
) -> None:
    ids = _seed_base_company(client, db_session, symbol="KEYORD", isin="INE001R01002")
    r1 = client.post(
        f"/api/v1/reports/companies/{ids['company_id']}/generate",
        json={
            "as_of_date": "2026-06-15",
            "security_id": ids["security_id"],
            "analyst_notes": {"valuation": "Note V", "cover": "Note C"},
        },
    ).json()
    r2 = client.post(
        f"/api/v1/reports/companies/{ids['company_id']}/generate",
        json={
            "as_of_date": "2026-06-15",
            "security_id": ids["security_id"],
            "analyst_notes": {"cover": "Note C", "valuation": "Note V"},
        },
    ).json()
    assert r1["reproducibility_hash"] == r2["reproducibility_hash"]

    ist = timezone(timedelta(hours=5, minutes=30))
    ts_utc = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    ts_ist = datetime(2026, 6, 1, 15, 30, tzinfo=ist)
    assert compute_reproducibility_hash({"ts": ts_utc}) == compute_reproducibility_hash(
        {"ts": ts_ist}
    )


def test_decimal_precision_preserved_without_float_rounding() -> None:
    d_a = Decimal("0.12345678901234567890")
    d_b = Decimal("0.12345678901234567891")
    assert canonical_json({"x": d_a}) == '{"x":"0.12345678901234567890"}'
    assert compute_reproducibility_hash({"x": d_a}) != compute_reproducibility_hash(
        {"x": d_b}
    )


def test_changed_assumption_upstream_and_calc_version_are_distinguished(
    client: TestClient, db_session: Session
) -> None:
    ids = _seed_base_company(client, db_session, symbol="DIFF", isin="INE001R01003")
    _add_valuation(
        db_session,
        company_id=ids["company_id"],
        security_id=ids["security_id"],
        period_id=ids["period_id"],
        assumptions={"target_pe": "15.00"},
    )
    base = client.post(
        f"/api/v1/reports/companies/{ids['company_id']}/generate",
        json={
            "as_of_date": "2026-06-15",
            "security_id": ids["security_id"],
            "analyst_notes": {"executive_summary": "Note 1"},
        },
    ).json()

    # 1. Change one assumption (analyst note) -> assumptions_or_config_changed
    changed_note = client.post(
        f"/api/v1/reports/companies/{ids['company_id']}/generate",
        json={
            "as_of_date": "2026-06-15",
            "security_id": ids["security_id"],
            "analyst_notes": {"executive_summary": "Note 2"},
        },
    ).json()
    assert changed_note["reproducibility_hash"] != base["reproducibility_hash"]
    assert changed_note["content_checksum"] != base["content_checksum"]
    v_note = client.get(
        f"/api/v1/reports/{base['id']}/reproducibility",
        params={"compare_to": changed_note["id"]},
    ).json()
    assert v_note["status"] == "assumptions_or_config_changed"

    # 2. Newer upstream ValuationRun -> upstream_changed
    _add_valuation(
        db_session,
        company_id=ids["company_id"],
        security_id=ids["security_id"],
        period_id=ids["period_id"],
        assumptions={"target_pe": "15.00"},
    )
    changed_upstream = client.post(
        f"/api/v1/reports/companies/{ids['company_id']}/generate",
        json={
            "as_of_date": "2026-06-15",
            "security_id": ids["security_id"],
            "analyst_notes": {"executive_summary": "Note 1"},
        },
    ).json()
    assert changed_upstream["reproducibility_hash"] != base["reproducibility_hash"]
    v_up = client.get(
        f"/api/v1/reports/{base['id']}/reproducibility",
        params={"compare_to": changed_upstream["id"]},
    ).json()
    assert v_up["status"] == "upstream_changed"

    # 3. Different calculation version -> unavailable when not in current runtime
    val2 = _add_valuation(
        db_session,
        company_id=ids["company_id"],
        security_id=ids["security_id"],
        period_id=ids["period_id"],
        assumptions={"target_pe": "15.00"},
        formula_version="valuation.v0_legacy",
    )
    # Give val2 a newer calculated_at so it is selected
    val2.calculated_at = datetime(2026, 6, 1, 11, 0, tzinfo=UTC)
    db_session.commit()
    changed_calc = client.post(
        f"/api/v1/reports/companies/{ids['company_id']}/generate",
        json={
            "as_of_date": "2026-06-15",
            "security_id": ids["security_id"],
            "analyst_notes": {"executive_summary": "Note 1"},
        },
    ).json()
    assert changed_calc["reproducibility_hash"] != base["reproducibility_hash"]
    # Because valuation.v0_legacy is not in SUPPORTED_CALCULATION_VERSIONS, verification
    # must NOT falsely claim exact replay!
    v_calc = client.get(f"/api/v1/reports/{changed_calc['id']}/reproducibility").json()
    assert v_calc["status"] == "calculation_implementation_unavailable"
    assert "valuation_formula_version:pe:valuation.v0_legacy" in (
        v_calc["unavailable_calculation_versions"]
    )


def test_scenario_creation_preserves_parent_run_immutability(
    client: TestClient, db_session: Session
) -> None:
    ids = _seed_base_company(client, db_session, symbol="SCEN", isin="INE001R01004")
    parent = client.post(
        f"/api/v1/reports/companies/{ids['company_id']}/generate",
        json={
            "as_of_date": "2026-06-15",
            "security_id": ids["security_id"],
            "analyst_notes": {"valuation": "Base case"},
        },
    ).json()

    scenario = client.post(
        f"/api/v1/reports/companies/{ids['company_id']}/generate",
        json={
            "as_of_date": "2026-06-15",
            "security_id": ids["security_id"],
            "analyst_notes": {"valuation": "Bear case sensitivity"},
            "parent_run_id": parent["id"],
            "scenario_label": "bear_case",
        },
    )
    assert scenario.status_code == 201
    scen = scenario.json()
    assert scen["id"] != parent["id"]
    assert scen["parent_run_id"] == parent["id"]
    assert scen["scenario_label"] == "bear_case"
    assert scen["reproducibility_hash"] != parent["reproducibility_hash"]

    # Re-fetch parent and verify zero mutation
    parent_after = client.get(f"/api/v1/reports/{parent['id']}").json()
    assert parent_after["reproducibility_hash"] == parent["reproducibility_hash"]
    assert parent_after["content_checksum"] == parent["content_checksum"]
    assert parent_after["reproducibility_manifest_json"] == parent["reproducibility_manifest_json"]


def test_missing_mismatched_parent_and_tampered_manifest_validation(
    client: TestClient, db_session: Session
) -> None:
    ids_a = _seed_base_company(client, db_session, symbol="VALA", isin="INE001R01005")
    ids_b = _seed_base_company(client, db_session, symbol="VALB", isin="INE001R01006")

    # Missing parent_run_id -> 404
    r_missing = client.post(
        f"/api/v1/reports/companies/{ids_a['company_id']}/generate",
        json={
            "as_of_date": "2026-06-15",
            "security_id": ids_a["security_id"],
            "parent_run_id": str(uuid4()),
            "scenario_label": "orphan",
        },
    )
    assert r_missing.status_code == 404

    # Parent belonging to another company -> 422
    parent_b = client.post(
        f"/api/v1/reports/companies/{ids_b['company_id']}/generate",
        json={"as_of_date": "2026-06-15", "security_id": ids_b["security_id"]},
    ).json()
    r_cross = client.post(
        f"/api/v1/reports/companies/{ids_a['company_id']}/generate",
        json={
            "as_of_date": "2026-06-15",
            "security_id": ids_a["security_id"],
            "parent_run_id": parent_b["id"],
            "scenario_label": "cross_company",
        },
    )
    assert r_cross.status_code == 422

    # Tampered manifest hash -> manifest_integrity_failed
    row = db_session.get(ResearchReportRun, UUID(parent_b["id"]))
    assert row is not None
    row.reproducibility_hash = "0" * 64
    db_session.commit()
    v_tampered = client.get(f"/api/v1/reports/{parent_b['id']}/reproducibility").json()
    assert v_tampered["status"] == "manifest_integrity_failed"
    assert v_tampered["manifest_valid"] is False


def test_output_mismatch_with_same_inputs_detected(
    client: TestClient, db_session: Session
) -> None:
    ids = _seed_base_company(client, db_session, symbol="OUTM", isin="INE001R01007")
    r1 = client.post(
        f"/api/v1/reports/companies/{ids['company_id']}/generate",
        json={"as_of_date": "2026-06-15", "security_id": ids["security_id"]},
    ).json()
    r2 = client.post(
        f"/api/v1/reports/companies/{ids['company_id']}/generate",
        json={"as_of_date": "2026-06-15", "security_id": ids["security_id"]},
    ).json()

    row2 = db_session.get(ResearchReportRun, UUID(r2["id"]))
    assert row2 is not None
    row2.content_checksum = "f" * 64
    db_session.commit()

    res = client.get(
        f"/api/v1/reports/{r1['id']}/reproducibility",
        params={"compare_to": r2["id"]},
    ).json()
    assert res["status"] == "output_mismatch_same_inputs"


def test_legacy_run_readable_and_marked_legacy_unverified(
    client: TestClient, db_session: Session
) -> None:
    ids = _seed_base_company(client, db_session, symbol="LEGC", isin="INE001R01008")
    legacy = ResearchReportRun(
        id=uuid4(),
        company_id=UUID(ids["company_id"]),
        security_id=UUID(ids["security_id"]),
        financial_period_id=UUID(ids["period_id"]),
        template_assignment_id=None,
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        as_of_date=date(2026, 6, 15),
        reporting_basis="consolidated",
        report_catalogue_version="research_report.v1",
        report_catalogue_revision="1.0.0",
        input_snapshot_json={"company_id": ids["company_id"]},
        data_coverage_json={},
        missing_data_json=[],
        limitations_json=[],
        methodology_json={},
        disclaimer="Informational only.",
        content_checksum="a" * 64,
        parent_run_id=None,
        scenario_label=None,
        reproducibility_hash=None,
        reproducibility_manifest_json=None,
        created_by="system",
        generated_at=datetime(2026, 6, 15, 10, 0, tzinfo=UTC),
    )
    db_session.add(legacy)
    db_session.commit()

    fetched = client.get(f"/api/v1/reports/{legacy.id}")
    assert fetched.status_code == 200
    assert fetched.json()["reproducibility_hash"] is None

    verify = client.get(f"/api/v1/reports/{legacy.id}/reproducibility")
    assert verify.status_code == 200
    assert verify.json()["status"] == "legacy_unverified"
    assert verify.json()["manifest_valid"] is False


def test_alembic_0017_upgrade_and_downgrade_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "alembic_0017.db"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("EQUITYINTEL_DATABASE_URL", db_url)
    get_settings.cache_clear()
    backend_dir = Path(__file__).resolve().parents[1]
    try:
        cfg = Config(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "migrations"))
        command.upgrade(cfg, "0017_reproducibility_manifest")

        engine = create_db_engine(db_url)
        cols = {c["name"] for c in inspect(engine).get_columns("research_report_runs")}
        assert {
            "parent_run_id",
            "scenario_label",
            "reproducibility_hash",
            "reproducibility_manifest_json",
        }.issubset(cols)
        engine.dispose()

        command.downgrade(cfg, "base")
        engine = create_db_engine(db_url)
        assert "research_report_runs" not in inspect(engine).get_table_names()
        engine.dispose()
    finally:
        get_settings.cache_clear()
