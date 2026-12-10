"""T28 end-to-end universal stock-to-report coverage matrix tests."""

from collections.abc import Generator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import create_db_engine, create_session_factory
from app.financials.models import FinancialLineItem, FinancialPeriod
from app.main import create_app
from app.market_data.models import MarketObservation
from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.securities.ingestion import ingest_security_master
from app.securities.schemas import SecurityMasterIngestRequest


@pytest.fixture()
def db_and_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[Session, TestClient], None, None]:
    db_file = tmp_path / "t28_matrix.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("EQUITYINTEL_DATABASE_URL", db_url)
    get_settings.cache_clear()

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(cfg, "head")

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    app = create_app()
    client = TestClient(app)

    with session_factory() as session:
        yield session, client

    engine.dispose()
    get_settings.cache_clear()


def _seed_provenance(
    db: Session, name: str
) -> tuple[DataSource, SourceRetrieval, NormalizedRecord]:
    now = datetime.now(UTC)
    src = DataSource(
        provider_name=name,
        source_type="EXCHANGE_FILING",
        licensing_status="permitted",
        is_active=True,
    )
    db.add(src)
    db.flush()
    ret = SourceRetrieval(
        data_source_id=src.id,
        retrieved_at=now,
        published_at=datetime(2026, 2, 15, tzinfo=UTC),
        retrieval_status="succeeded",
        source_reference=f"ref:{name}",
        payload_checksum="a" * 64,
    )
    db.add(ret)
    db.flush()
    raw = RawPayload(
        retrieval_id=ret.id,
        content_type="application/json",
        raw_content="{}",
        payload_checksum="a" * 64,
        byte_size=2,
    )
    db.add(raw)
    db.flush()
    norm = NormalizedRecord(
        data_source_id=src.id,
        retrieval_id=ret.id,
        raw_payload_id=raw.id,
        record_domain="financial_statement",
        transformation_id="t28.fixture.v1",
        transformed_at=now,
        normalization_status="normalized",
        normalized_data_json={},
    )
    db.add(norm)
    db.flush()
    return src, ret, norm


def _seed_market_bar(
    db: Session,
    *,
    security_id: UUID,
    src: DataSource,
    ret: SourceRetrieval,
    norm: NormalizedRecord,
    close_price: Decimal,
) -> None:
    db.add(
        MarketObservation(
            security_id=security_id,
            data_source_id=src.id,
            retrieval_id=ret.id,
            normalized_record_id=norm.id,
            trading_date=date(2026, 3, 30),
            open=close_price,
            high=close_price,
            low=close_price,
            close=close_price,
            volume=100000,
            adjustment_policy="unadjusted",
            currency="INR",
            retrieved_at=ret.retrieved_at,
        )
    )
    db.flush()


def _seed_financials(
    db: Session,
    *,
    company_id: UUID,
    src: DataSource,
    ret: SourceRetrieval,
    norm: NormalizedRecord,
    items: list[tuple[str, str, Decimal, str]],
) -> UUID:
    period = FinancialPeriod(
        company_id=company_id,
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
        fiscal_year="FY2025-26",
        reporting_frequency="annual",
        reporting_basis="consolidated",
        published_at=datetime(2026, 2, 15, tzinfo=UTC),
        currency="INR",
        data_source_id=src.id,
        retrieval_id=ret.id,
        normalized_record_id=norm.id,
    )
    db.add(period)
    db.flush()
    for stmt_type, key, val, unit in items:
        db.add(
            FinancialLineItem(
                financial_period_id=period.id,
                statement_type=stmt_type,
                metric_key=key,
                original_label=key,
                reported_value=val,
                unit=unit,
                data_source_id=src.id,
                retrieval_id=ret.id,
                normalized_record_id=norm.id,
            )
        )
    db.commit()
    return period.id


def test_t28_nine_company_end_to_end_coverage_matrix(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client

    nse_csv = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\n"
        "IREDA,Indian Renewable Energy Development Agency Limited,EQ,29-NOV-2023,INE202E01016\n"
        "INFY,Infosys Limited,EQ,08-FEB-1995,INE009A01021\n"
        "IRFC,Indian Railway Finance Corporation Limited,EQ,29-JAN-2021,INE053F01010\n"
        "RVNL,Rail Vikas Nigam Limited,EQ,11-APR-2019,INE415G01027\n"
        "HDFCBANK,HDFC Bank Limited,EQ,08-NOV-1995,INE040A01034\n"
        "TCS,Tata Consultancy Services Limited,EQ,25-AUG-2004,INE467B01029\n"
        "TECHM,Tech Mahindra Limited,EQ,28-AUG-2006,INE669C01036\n"
        "UNCLASS,Unclassified Holdings Limited,EQ,01-JAN-2020,INE991A01011\n"
        "CONFLICTCO,Conflicting Sector Corp Limited,EQ,01-JAN-2020,INE992A01012\n"
    )
    bse_csv = (
        "Security Code,Security Id,Issuer Name,Group,ISIN No,Status,Listing Date\n"
        "500180,HDFCBANK,HDFC Bank Limited,A,INE040A01034,Active,1995-11-08\n"
    )
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="NSE", csv_content=nse_csv))
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="BSE", csv_content=bse_csv))

    def _resolve(symbol: str) -> tuple[UUID, UUID]:
        res = client.get("/api/v1/securities/search", params={"q": symbol})
        assert res.status_code == 200
        m = res.json()["matches"][0]
        return UUID(m["company_id"]), UUID(m["security_id"])

    # Resolve all 9 issuers (HDFCBANK has both NSE and BSE matches)
    hdfc_search = client.get("/api/v1/securities/search", params={"q": "HDFCBANK"}).json()
    assert hdfc_search["resolution_status"] == "ambiguous"
    assert len(hdfc_search["matches"]) == 2
    assert len({m["company_id"] for m in hdfc_search["matches"]}) == 1

    ireda_c, ireda_s = _resolve("IREDA")
    infy_c, infy_s = _resolve("INFY")
    irfc_c, irfc_s = _resolve("IRFC")
    rvnl_c, rvnl_s = _resolve("RVNL")
    hdfc_c, hdfc_s = _resolve("HDFCBANK")
    tcs_c, tcs_s = _resolve("TCS")
    techm_c, techm_s = _resolve("TECHM")
    unclass_c, unclass_s = _resolve("UNCLASS")
    conflict_c, conflict_s = _resolve("CONFLICTCO")

    # Classify & assign templates for the 7 research-ready companies + 1 ambiguous
    for cid, sec, ind in (
        (ireda_c, "Financial Services", "NBFC"),
        (infy_c, "Information Technology", "IT Services"),
        (irfc_c, "Financial Services", "NBFC"),
        (rvnl_c, "Industrials", "Construction"),
        (hdfc_c, "Financial Services", "Banking"),
        (tcs_c, "Information Technology", "IT Services"),
        (techm_c, "Information Technology", "IT Services"),
    ):
        r = client.post(
            f"/api/v1/securities/companies/{cid}/classification",
            json={
                "sector": sec,
                "industry": ind,
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-01-01",
                "auto_assign_template": True,
            },
        )
        assert r.status_code == 201
        assert r.json()["onboarding_state"] == "research_ready"

    ambig_resp = client.post(
        f"/api/v1/securities/companies/{conflict_c}/classification",
        json={
            "sector": "Information Technology",
            "industry": "NBFC",
            "classification_source": "external_filing",
            "source_reference": "Conflicting filing",
        },
    )
    assert ambig_resp.status_code == 201
    assert ambig_resp.json()["onboarding_state"] == "classification_awaiting_review"

    src, ret, norm = _seed_provenance(db, "T28 Pilot & Fixture Exchange Filings")

    lender_items = [
        ("income_statement", "revenue_from_operations", Decimal("9000"), "crores"),
        ("income_statement", "other_income", Decimal("500"), "crores"),
        ("income_statement", "total_income", Decimal("9500"), "crores"),
        ("income_statement", "total_expenses", Decimal("6500"), "crores"),
        ("income_statement", "net_interest_income", Decimal("5000"), "crores"),
        ("income_statement", "profit_before_tax", Decimal("3000"), "crores"),
        ("income_statement", "profit_after_tax", Decimal("2250"), "crores"),
        ("balance_sheet", "total_assets", Decimal("120000"), "crores"),
        ("balance_sheet", "total_liabilities", Decimal("100000"), "crores"),
        ("balance_sheet", "total_equity", Decimal("20000"), "crores"),
        ("balance_sheet", "total_equity_and_liabilities", Decimal("120000"), "crores"),
        ("balance_sheet", "closing_diluted_shares", Decimal("200"), "crores"),
        ("balance_sheet", "gross_npa", Decimal("1.5"), "percentage"),
        ("balance_sheet", "net_npa", Decimal("0.6"), "percentage"),
        ("balance_sheet", "capital_adequacy_ratio", Decimal("18.5"), "percentage"),
        ("cash_flow", "operating_cash_flow", Decimal("4000"), "crores"),
        ("cash_flow", "investing_cash_flow", Decimal("-1500"), "crores"),
        ("cash_flow", "financing_cash_flow", Decimal("-1500"), "crores"),
        ("cash_flow", "net_change_in_cash", Decimal("1000"), "crores"),
    ]
    operating_items = [
        ("income_statement", "revenue_from_operations", Decimal("150000"), "crores"),
        ("income_statement", "other_income", Decimal("2000"), "crores"),
        ("income_statement", "total_income", Decimal("152000"), "crores"),
        ("income_statement", "total_expenses", Decimal("113000"), "crores"),
        ("income_statement", "ebit", Decimal("38000"), "crores"),
        ("income_statement", "profit_before_tax", Decimal("39000"), "crores"),
        ("income_statement", "profit_after_tax", Decimal("29000"), "crores"),
        ("income_statement", "weighted_average_diluted_shares", Decimal("400"), "crores"),
        ("balance_sheet", "total_assets", Decimal("130000"), "crores"),
        ("balance_sheet", "total_liabilities", Decimal("45000"), "crores"),
        ("balance_sheet", "total_equity", Decimal("85000"), "crores"),
        ("balance_sheet", "total_equity_and_liabilities", Decimal("130000"), "crores"),
        ("balance_sheet", "total_debt", Decimal("5000"), "crores"),
        ("balance_sheet", "closing_diluted_shares", Decimal("400"), "crores"),
        ("cash_flow", "operating_cash_flow", Decimal("32000"), "crores"),
        ("cash_flow", "investing_cash_flow", Decimal("-14500"), "crores"),
        ("cash_flow", "financing_cash_flow", Decimal("-15000"), "crores"),
        ("cash_flow", "net_change_in_cash", Decimal("2500"), "crores"),
    ]

    # Seed COMPLETE financials + market bars + validation + ratios + valuation for 4 companies
    for cid, sid, items, px, method in (
        (ireda_c, ireda_s, lender_items, Decimal("180"), "pb"),
        (hdfc_c, hdfc_s, lender_items, Decimal("1700"), "pb"),
        (infy_c, infy_s, operating_items, Decimal("1550"), "pe"),
        (tcs_c, tcs_s, operating_items, Decimal("3900"), "pe"),
    ):
        _seed_market_bar(db, security_id=sid, src=src, ret=ret, norm=norm, close_price=px)
        pid = _seed_financials(db, company_id=cid, src=src, ret=ret, norm=norm, items=items)
        assert client.post(f"/api/v1/quality/financial-periods/{pid}/validate").status_code == 200
        assert client.post(f"/api/v1/ratios/financial-periods/{pid}/calculate").status_code == 200
        val_r = client.post(
            f"/api/v1/valuations/companies/{cid}/calculate",
            json={"method_id": method, "valuation_date": "2026-03-31", "security_id": str(sid)},
        )
        assert val_r.status_code == 201
        assert val_r.json()["status"] == "calculated"

    # Seed incomplete financials for TECHM (missing weighted_average_diluted_shares -> P/E blocked)
    techm_items = [it for it in operating_items if it[1] != "weighted_average_diluted_shares"]
    _seed_market_bar(
        db, security_id=techm_s, src=src, ret=ret, norm=norm, close_price=Decimal("1300")
    )
    techm_pid = _seed_financials(
        db, company_id=techm_c, src=src, ret=ret, norm=norm, items=techm_items
    )
    assert client.post(f"/api/v1/quality/financial-periods/{techm_pid}/validate").status_code == 200
    techm_val = client.post(
        f"/api/v1/valuations/companies/{techm_c}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-03-31", "security_id": str(techm_s)},
    )
    assert techm_val.status_code == 201
    assert techm_val.json()["status"] == "insufficient_data"

    # Verify research profiles & report/PDF outcomes across all 9 companies
    outcomes: dict[str, int] = {"COMPLETE": 0, "PARTIAL": 0, "BLOCKED": 0}
    for label, cid, sid, expected in (
        ("IREDA", ireda_c, ireda_s, "COMPLETE"),
        ("INFY", infy_c, infy_s, "COMPLETE"),
        ("HDFCBANK", hdfc_c, hdfc_s, "COMPLETE"),
        ("TCS", tcs_c, tcs_s, "COMPLETE"),
        ("IRFC", irfc_c, irfc_s, "PARTIAL"),
        ("RVNL", rvnl_c, rvnl_s, "PARTIAL"),
        ("TECHM", techm_c, techm_s, "PARTIAL"),
        ("UNCLASS", unclass_c, unclass_s, "BLOCKED"),
        ("CONFLICTCO", conflict_c, conflict_s, "BLOCKED"),
    ):
        prof = client.get(
            f"/api/v1/securities/companies/{cid}/research-profile",
            params={"security_id": str(sid), "as_of_date": "2026-03-31"},
        )
        assert prof.status_code == 200, label
        pdata = prof.json()
        rep = client.post(
            f"/api/v1/reports/companies/{cid}/generate",
            json={"as_of_date": "2026-03-31", "security_id": str(sid)},
        )
        if expected == "BLOCKED":
            assert pdata["expected_report_outcome"] == "blocked"
            assert rep.status_code == 422
            outcomes["BLOCKED"] += 1
        else:
            assert rep.status_code == 201
            rdata = rep.json()
            pdf = client.get(f"/api/v1/reports/{rdata['id']}/pdf")
            assert pdf.status_code == 200
            assert pdf.content.startswith(b"%PDF-")
            if expected == "COMPLETE":
                assert pdata["expected_report_outcome"] == "complete_eligible"
                assert "valuation_runs" not in rdata["missing_data_json"]
                outcomes["COMPLETE"] += 1
            else:
                assert pdata["expected_report_outcome"] == "partial_eligible"
                assert len(rdata["missing_data_json"]) > 0
                outcomes["PARTIAL"] += 1

    assert outcomes == {"COMPLETE": 4, "PARTIAL": 3, "BLOCKED": 2}

    cov_rep = client.get(
        "/api/v1/securities/research-coverage-report",
        params={"as_of_date": "2026-03-31"},
    )
    assert cov_rep.status_code == 200
    cdata = cov_rep.json()
    assert cdata["total_searchable_companies"] == 9
    assert cdata["total_searchable_securities"] == 10
    assert cdata["complete_report_eligible_companies"] == 4
    assert cdata["partial_report_eligible_companies"] == 3
    assert cdata["legitimately_blocked_companies"] == 2


def test_t28_r1_evidence_based_readiness_edge_cases(
    db_and_client: tuple[Session, TestClient],
) -> None:
    from app.quality import rules as quality_rules
    from app.quality.models import ValidationResult

    db, client = db_and_client
    nse_csv = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\n"
        "VALIDCO,Valid Complete Limited,EQ,01-JAN-2020,INE101A01011\n"
        "STALECO,Stale Market Limited,EQ,01-JAN-2020,INE102A01012\n"
        "UNRELVAL,Unrelated Valuation Limited,EQ,01-JAN-2020,INE103A01013\n"
        "FAILQUAL,Failed Quality Limited,EQ,01-JAN-2020,INE104A01014\n"
        "FUTPER,Future Period Limited,EQ,01-JAN-2020,INE105A01015\n"
        "UNSUPCO,Unsupported Sector Limited,EQ,01-JAN-2020,INE106A01016\n"
        "UNCLASSCO,Unclassified Co Limited,EQ,01-JAN-2020,INE107A01017\n"
        "AMBIGCO,Ambiguous Co Limited,EQ,01-JAN-2020,INE108A01018\n"
    )
    bse_csv = (
        "Security Code,Security Id,Issuer Name,Group,ISIN No,Status,Listing Date\n"
        "500999,UNRELVAL,Unrelated Valuation Limited,A,INE103A01013,Active,2020-01-01\n"
    )
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="NSE", csv_content=nse_csv))
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="BSE", csv_content=bse_csv))

    def _ids(sym: str) -> tuple[UUID, UUID]:
        m = client.get("/api/v1/securities/search", params={"q": sym}).json()["matches"][0]
        return UUID(m["company_id"]), UUID(m["security_id"])

    valid_c, valid_s = _ids("VALIDCO")
    stale_c, stale_s = _ids("STALECO")
    unrel_matches = client.get("/api/v1/securities/search", params={"q": "UNRELVAL"}).json()[
        "matches"
    ]
    unrel_c = UUID(unrel_matches[0]["company_id"])
    unrel_nse_s = UUID(next(m["security_id"] for m in unrel_matches if m["exchange"] == "NSE"))
    unrel_bse_s = UUID(next(m["security_id"] for m in unrel_matches if m["exchange"] == "BSE"))
    failq_c, failq_s = _ids("FAILQUAL")
    fut_c, fut_s = _ids("FUTPER")
    unsup_c, _ = _ids("UNSUPCO")
    unclass_c, _ = _ids("UNCLASSCO")
    ambig_c, _ = _ids("AMBIGCO")

    for cid in (valid_c, stale_c, unrel_c, failq_c, fut_c):
        assert (
            client.post(
                f"/api/v1/securities/companies/{cid}/classification",
                json={
                    "sector": "Information Technology",
                    "industry": "IT Services",
                    "classification_source": "analyst_reviewed",
                    "effective_date": "2026-01-01",
                    "auto_assign_template": True,
                },
            ).status_code
            == 201
        )

    assert (
        client.post(
            f"/api/v1/securities/companies/{unsup_c}/classification",
            json={
                "sector": "Media & Entertainment",
                "industry": "Broadcasting",
                "classification_source": "analyst_reviewed",
            },
        ).json()["onboarding_state"]
        == "unsupported_classification"
    )
    assert (
        client.post(
            f"/api/v1/securities/companies/{ambig_c}/classification",
            json={
                "sector": "Information Technology",
                "industry": "NBFC",
                "classification_source": "external_filing",
                "source_reference": "ambig",
            },
        ).json()["onboarding_state"]
        == "classification_awaiting_review"
    )

    src, ret, norm = _seed_provenance(db, "T28-R1 Edge Case Filings")
    op_items = [
        ("income_statement", "revenue_from_operations", Decimal("10000"), "crores"),
        ("income_statement", "other_income", Decimal("200"), "crores"),
        ("income_statement", "total_income", Decimal("10200"), "crores"),
        ("income_statement", "total_expenses", Decimal("7600"), "crores"),
        ("income_statement", "ebit", Decimal("2500"), "crores"),
        ("income_statement", "profit_before_tax", Decimal("2600"), "crores"),
        ("income_statement", "profit_after_tax", Decimal("2000"), "crores"),
        ("income_statement", "weighted_average_diluted_shares", Decimal("100"), "crores"),
        ("balance_sheet", "total_assets", Decimal("12000"), "crores"),
        ("balance_sheet", "total_liabilities", Decimal("4000"), "crores"),
        ("balance_sheet", "total_equity", Decimal("8000"), "crores"),
        ("balance_sheet", "total_equity_and_liabilities", Decimal("12000"), "crores"),
        ("balance_sheet", "total_debt", Decimal("500"), "crores"),
        ("balance_sheet", "closing_diluted_shares", Decimal("100"), "crores"),
        ("cash_flow", "operating_cash_flow", Decimal("2100"), "crores"),
        ("cash_flow", "investing_cash_flow", Decimal("-900"), "crores"),
        ("cash_flow", "financing_cash_flow", Decimal("-900"), "crores"),
        ("cash_flow", "net_change_in_cash", Decimal("300"), "crores"),
    ]

    # 1. Valid complete company
    _seed_market_bar(
        db, security_id=valid_s, src=src, ret=ret, norm=norm, close_price=Decimal("500")
    )
    v_pid = _seed_financials(db, company_id=valid_c, src=src, ret=ret, norm=norm, items=op_items)
    assert client.post(f"/api/v1/quality/financial-periods/{v_pid}/validate").status_code == 200
    assert client.post(f"/api/v1/ratios/financial-periods/{v_pid}/calculate").status_code == 200
    assert (
        client.post(
            f"/api/v1/valuations/companies/{valid_c}/calculate",
            json={"method_id": "pe", "valuation_date": "2026-03-31", "security_id": str(valid_s)},
        ).json()["status"]
        == "calculated"
    )
    assert (
        client.get(
            f"/api/v1/securities/companies/{valid_c}/research-profile",
            params={"security_id": str(valid_s), "as_of_date": "2026-03-31"},
        ).json()["expected_report_outcome"]
        == "complete_eligible"
    )

    # 2. Stale market observation (2026-01-01 vs as_of_date 2026-03-31)
    db.add(
        MarketObservation(
            security_id=stale_s,
            data_source_id=src.id,
            retrieval_id=ret.id,
            normalized_record_id=norm.id,
            trading_date=date(2026, 1, 1),
            open=Decimal("100"),
            high=Decimal("100"),
            low=Decimal("100"),
            close=Decimal("100"),
            volume=1000,
            adjustment_policy="unadjusted",
            currency="INR",
            retrieved_at=ret.retrieved_at,
        )
    )
    s_pid = _seed_financials(db, company_id=stale_c, src=src, ret=ret, norm=norm, items=op_items)
    client.post(f"/api/v1/quality/financial-periods/{s_pid}/validate")
    client.post(f"/api/v1/ratios/financial-periods/{s_pid}/calculate")
    client.post(
        f"/api/v1/valuations/companies/{stale_c}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-03-31", "security_id": str(stale_s)},
    )
    stale_prof = client.get(
        f"/api/v1/securities/companies/{stale_c}/research-profile",
        params={"security_id": str(stale_s), "as_of_date": "2026-03-31"},
    ).json()
    assert stale_prof["expected_report_outcome"] == "partial_eligible"
    assert any("stale_market_observations" in r for r in stale_prof["report_readiness_notes"])

    # 3. Unrelated security's market observation + calculated valuation (BSE has bar, NSE does not)
    _seed_market_bar(
        db, security_id=unrel_bse_s, src=src, ret=ret, norm=norm, close_price=Decimal("250")
    )
    u_pid = _seed_financials(db, company_id=unrel_c, src=src, ret=ret, norm=norm, items=op_items)
    client.post(f"/api/v1/quality/financial-periods/{u_pid}/validate")
    client.post(f"/api/v1/ratios/financial-periods/{u_pid}/calculate")
    client.post(
        f"/api/v1/valuations/companies/{unrel_c}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-03-31", "security_id": str(unrel_bse_s)},
    )
    unrel_nse_prof = client.get(
        f"/api/v1/securities/companies/{unrel_c}/research-profile",
        params={"security_id": str(unrel_nse_s), "as_of_date": "2026-03-31"},
    ).json()
    assert unrel_nse_prof["expected_report_outcome"] == "partial_eligible"
    assert any("missing_market_observations" in r for r in unrel_nse_prof["report_readiness_notes"])

    # 4. Failed financial quality validation
    _seed_market_bar(
        db, security_id=failq_s, src=src, ret=ret, norm=norm, close_price=Decimal("300")
    )
    fq_pid = _seed_financials(db, company_id=failq_c, src=src, ret=ret, norm=norm, items=op_items)
    db.add(
        ValidationResult(
            rule_set_id=quality_rules.RULE_SET_ID,
            rule_id=quality_rules.FIN_IS_PROFIT_BEFORE_TAX,
            entity_type="financial_period",
            entity_id=fq_pid,
            company_id=failq_c,
            financial_period_id=fq_pid,
            status="failed",
            severity="error",
            explanation="Simulated quality failure",
        )
    )
    db.commit()
    fq_prof = client.get(
        f"/api/v1/securities/companies/{failq_c}/research-profile",
        params={"security_id": str(failq_s), "as_of_date": "2026-03-31"},
    ).json()
    assert fq_prof["expected_report_outcome"] == "partial_eligible"
    assert any("failed_quality_validation" in r for r in fq_prof["report_readiness_notes"])

    # 5. Incompatible reporting period (published after as_of_date)
    _seed_market_bar(db, security_id=fut_s, src=src, ret=ret, norm=norm, close_price=Decimal("400"))
    fut_period = FinancialPeriod(
        company_id=fut_c,
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
        fiscal_year="FY2025-26",
        reporting_frequency="annual",
        reporting_basis="consolidated",
        published_at=datetime(2026, 5, 1, tzinfo=UTC),
        currency="INR",
        data_source_id=src.id,
        retrieval_id=ret.id,
        normalized_record_id=norm.id,
    )
    db.add(fut_period)
    db.commit()
    fut_prof = client.get(
        f"/api/v1/securities/companies/{fut_c}/research-profile",
        params={"security_id": str(fut_s), "as_of_date": "2026-03-31"},
    ).json()
    assert fut_prof["expected_report_outcome"] == "partial_eligible"
    assert any("future_financial_publication_date" in r for r in fut_prof["report_readiness_notes"])

    # 6. Blocked states: unclassified, ambiguous, unsupported
    for bc in (unclass_c, ambig_c, unsup_c):
        assert (
            client.get(
                f"/api/v1/securities/companies/{bc}/research-profile",
                params={"as_of_date": "2026-03-31"},
            ).json()["expected_report_outcome"]
            == "blocked"
        )

    # 7. Universe coverage report uses the exact same shared readiness evaluator
    # Complete = VALIDCO + UNRELVAL (at company level UNRELVAL's BSE bar/val is valid) = 2
    cov = client.get(
        "/api/v1/securities/research-coverage-report",
        params={"as_of_date": "2026-03-31"},
    ).json()
    assert cov["complete_report_eligible_companies"] == 2
    assert cov["partial_report_eligible_companies"] == 3
    assert cov["legitimately_blocked_companies"] == 3


def test_t28_r1_r1_complete_evidence_validation_gaps(
    db_and_client: tuple[Session, TestClient],
    monkeypatch,
) -> None:
    """Verify all 14 T28-R1-R1 evidence-validation gaps across profile & coverage endpoints."""
    from sqlalchemy import delete, select

    from app.quality import rules as quality_rules
    from app.quality.models import ValidationResult
    from app.valuations.models import ValuationRun

    db, client = db_and_client

    # Register 14 isolated test companies (13 operating + 1 lender for incompatible-method test)
    symbols = [f"GAP{i:02d}" for i in range(1, 15)]
    nse_lines = ["SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER"]
    for idx, sym in enumerate(symbols, start=1):
        nse_lines.append(f"{sym},Gap Test Co {idx} Limited,EQ,01-JAN-2020,INE2{idx:02d}A01011")
    ingest_security_master(
        db, SecurityMasterIngestRequest(exchange="NSE", csv_content="\n".join(nse_lines))
    )

    def _ids(sym: str) -> tuple[UUID, UUID]:
        m = client.get("/api/v1/securities/search", params={"q": sym}).json()["matches"][0]
        return UUID(m["company_id"]), UUID(m["security_id"])

    cos = {sym: _ids(sym) for sym in symbols}
    for sym, (cid, _) in cos.items():
        sec, ind = (
            ("Financial Services", "NBFC")
            if sym == "GAP12"
            else ("Information Technology", "IT Services")
        )
        r = client.post(
            f"/api/v1/securities/companies/{cid}/classification",
            json={
                "sector": sec,
                "industry": ind,
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-01-01",
                "auto_assign_template": True,
            },
        )
        assert r.status_code == 201

    op_items = [
        ("income_statement", "revenue_from_operations", Decimal("10000"), "crores"),
        ("income_statement", "other_income", Decimal("200"), "crores"),
        ("income_statement", "total_income", Decimal("10200"), "crores"),
        ("income_statement", "total_expenses", Decimal("7600"), "crores"),
        ("income_statement", "ebit", Decimal("2500"), "crores"),
        ("income_statement", "profit_before_tax", Decimal("2600"), "crores"),
        ("income_statement", "profit_after_tax", Decimal("2000"), "crores"),
        ("income_statement", "weighted_average_diluted_shares", Decimal("100"), "crores"),
        ("balance_sheet", "total_assets", Decimal("12000"), "crores"),
        ("balance_sheet", "total_liabilities", Decimal("4000"), "crores"),
        ("balance_sheet", "total_equity", Decimal("8000"), "crores"),
        ("balance_sheet", "total_equity_and_liabilities", Decimal("12000"), "crores"),
        ("balance_sheet", "total_debt", Decimal("500"), "crores"),
        ("balance_sheet", "closing_diluted_shares", Decimal("100"), "crores"),
        ("cash_flow", "operating_cash_flow", Decimal("2100"), "crores"),
        ("cash_flow", "investing_cash_flow", Decimal("-900"), "crores"),
        ("cash_flow", "financing_cash_flow", Decimal("-900"), "crores"),
        ("cash_flow", "net_change_in_cash", Decimal("300"), "crores"),
    ]
    lender_items = [
        ("income_statement", "revenue_from_operations", Decimal("9000"), "crores"),
        ("income_statement", "other_income", Decimal("500"), "crores"),
        ("income_statement", "total_income", Decimal("9500"), "crores"),
        ("income_statement", "total_expenses", Decimal("6500"), "crores"),
        ("income_statement", "net_interest_income", Decimal("5000"), "crores"),
        ("income_statement", "profit_before_tax", Decimal("3000"), "crores"),
        ("income_statement", "profit_after_tax", Decimal("2250"), "crores"),
        ("balance_sheet", "total_assets", Decimal("120000"), "crores"),
        ("balance_sheet", "total_liabilities", Decimal("100000"), "crores"),
        ("balance_sheet", "total_equity", Decimal("20000"), "crores"),
        ("balance_sheet", "total_equity_and_liabilities", Decimal("120000"), "crores"),
        ("balance_sheet", "closing_diluted_shares", Decimal("200"), "crores"),
        ("balance_sheet", "gross_npa", Decimal("1.5"), "percentage"),
        ("balance_sheet", "net_npa", Decimal("0.6"), "percentage"),
        ("balance_sheet", "capital_adequacy_ratio", Decimal("18.5"), "percentage"),
        ("cash_flow", "operating_cash_flow", Decimal("4000"), "crores"),
        ("cash_flow", "investing_cash_flow", Decimal("-1500"), "crores"),
        ("cash_flow", "financing_cash_flow", Decimal("-1500"), "crores"),
        ("cash_flow", "net_change_in_cash", Decimal("1000"), "crores"),
    ]

    src_ok, ret_ok, norm_ok = _seed_provenance(db, "T28-R1-R1 Permitted Source")

    def _seed_complete_baseline(
        sym: str, *, items=op_items, method="pe"
    ) -> tuple[UUID, UUID, UUID]:
        cid, sid = cos[sym]
        _seed_market_bar(
            db, security_id=sid, src=src_ok, ret=ret_ok, norm=norm_ok, close_price=Decimal("500")
        )
        pid = _seed_financials(
            db, company_id=cid, src=src_ok, ret=ret_ok, norm=norm_ok, items=items
        )
        assert client.post(f"/api/v1/quality/financial-periods/{pid}/validate").status_code == 200
        assert client.post(f"/api/v1/ratios/financial-periods/{pid}/calculate").status_code == 200
        val = client.post(
            f"/api/v1/valuations/companies/{cid}/calculate",
            json={"method_id": method, "valuation_date": "2026-03-31", "security_id": str(sid)},
        )
        assert val.status_code == 201
        assert val.json()["status"] == "calculated"
        return cid, sid, pid

    # 14. Valid fully evidenced company (GAP14)
    c14, s14, _ = _seed_complete_baseline("GAP14")

    # 3. Retrieval linked to a different DataSource (GAP03)
    src_other = DataSource(
        provider_name="Other Source",
        source_type="EXCHANGE_FILING",
        licensing_status="permitted",
        is_active=True,
    )
    db.add(src_other)
    db.flush()
    ret_other_src = SourceRetrieval(
        data_source_id=src_other.id,
        retrieved_at=datetime.now(UTC),
        published_at=datetime(2026, 2, 15, tzinfo=UTC),
        retrieval_status="succeeded",
        source_reference="ref:other",
        payload_checksum="b" * 64,
    )
    db.add(ret_other_src)
    db.flush()
    raw_other_src = RawPayload(
        retrieval_id=ret_other_src.id,
        content_type="application/json",
        raw_content="{}",
        payload_checksum="b" * 64,
        byte_size=2,
    )
    db.add(raw_other_src)
    db.flush()
    norm_other_src = NormalizedRecord(
        data_source_id=src_ok.id,
        retrieval_id=ret_other_src.id,
        raw_payload_id=raw_other_src.id,
        record_domain="financial_statement",
        transformation_id="t28.fixture.v1",
        transformed_at=datetime.now(UTC),
        normalization_status="normalized",
        normalized_data_json={},
    )
    db.add(norm_other_src)
    db.flush()
    c3, s3 = cos["GAP03"]
    _seed_market_bar(
        db, security_id=s3, src=src_ok, ret=ret_ok, norm=norm_ok, close_price=Decimal("500")
    )
    p3 = _seed_financials(
        db, company_id=c3, src=src_ok, ret=ret_other_src, norm=norm_other_src, items=op_items
    )
    client.post(f"/api/v1/quality/financial-periods/{p3}/validate")
    client.post(f"/api/v1/ratios/financial-periods/{p3}/calculate")
    client.post(
        f"/api/v1/valuations/companies/{c3}/calculate",
        json={"method_id": "pe", "valuation_date": "2026-03-31", "security_id": str(s3)},
    )

    # 4. Unknown licensing (GAP04) & 5. Prohibited licensing (GAP05)
    for sym, lic in (("GAP04", "unknown"), ("GAP05", "prohibited")):
        s_bad, r_bad, n_bad = _seed_provenance(db, f"Src-{sym}")
        s_bad.licensing_status = lic
        db.flush()
        cx, sx = cos[sym]
        _seed_market_bar(
            db, security_id=sx, src=src_ok, ret=ret_ok, norm=norm_ok, close_price=Decimal("500")
        )
        px = _seed_financials(db, company_id=cx, src=s_bad, ret=r_bad, norm=n_bad, items=op_items)
        client.post(f"/api/v1/quality/financial-periods/{px}/validate")
        client.post(f"/api/v1/ratios/financial-periods/{px}/calculate")
        client.post(
            f"/api/v1/valuations/companies/{cx}/calculate",
            json={"method_id": "pe", "valuation_date": "2026-03-31", "security_id": str(sx)},
        )

    # 6. Missing financial-period publication timestamp (GAP06)
    c6, s6, p6 = _seed_complete_baseline("GAP06")
    db.get(FinancialPeriod, p6).published_at = None
    db.commit()

    # 7. Missing valuation publication timestamp (GAP07)
    c7, s7, p7 = _seed_complete_baseline("GAP07")
    v7 = db.scalars(select(ValuationRun).where(ValuationRun.company_id == c7)).first()
    v7.published_at = None
    db.commit()

    # 8. Future valuation publication timestamp (GAP08)
    c8, s8, p8 = _seed_complete_baseline("GAP08")
    v8 = db.scalars(select(ValuationRun).where(ValuationRun.company_id == c8)).first()
    v8.published_at = datetime(2026, 4, 15, tzinfo=UTC)
    db.commit()

    # 9. Incompatible reporting basis (GAP09): standalone period exists, consolidated requested
    c9, s9, p9 = _seed_complete_baseline("GAP09")
    db.get(FinancialPeriod, p9).reporting_basis = "standalone"
    db.commit()

    # 10. Missing required quality rule result (GAP10)
    c10, s10, p10 = _seed_complete_baseline("GAP10")
    db.execute(
        delete(ValidationResult).where(
            ValidationResult.financial_period_id == p10,
            ValidationResult.rule_id == quality_rules.FIN_CF_NET_CHANGE,
        )
    )
    db.commit()

    # 11. Required quality rule with insufficient_data (GAP11)
    c11, s11, p11 = _seed_complete_baseline("GAP11")
    vr11 = db.scalars(
        select(ValidationResult).where(
            ValidationResult.financial_period_id == p11,
            ValidationResult.rule_id == quality_rules.FIN_CF_NET_CHANGE,
        )
    ).first()
    vr11.status = "insufficient_data"
    db.commit()

    # 12. Valuation with incompatible template or method (GAP12): lender with mismatched template_id
    c12, s12, p12 = _seed_complete_baseline("GAP12", items=lender_items, method="pb")
    v12 = db.scalars(select(ValuationRun).where(ValuationRun.company_id == c12)).first()
    v12.template_id = "non_financial_operating_company"
    db.commit()

    # 13. Valuation with stale/incompatible price_date (GAP13)
    c13, s13, p13 = _seed_complete_baseline("GAP13")
    v13 = db.scalars(select(ValuationRun).where(ValuationRun.company_id == c13)).first()
    v13.price_date = date(2026, 1, 5)
    db.commit()

    # Check 3..13 via API
    checks = [
        (c3, s3, None, "mismatched_source_retrieval"),
        (cos["GAP04"][0], cos["GAP04"][1], None, "unpermitted_licensing"),
        (cos["GAP05"][0], cos["GAP05"][1], None, "prohibited_licensing"),
        (c6, s6, None, "missing_financial_publication_date"),
        (c7, s7, None, "invalid_valuation_publication_date"),
        (c8, s8, None, "invalid_valuation_publication_date"),
        (c9, s9, "consolidated", "incompatible_reporting_basis"),
        (c10, s10, None, "missing_quality_validation"),
        (c11, s11, None, "insufficient_quality_validation"),
        (c12, s12, None, "incompatible_valuation_template_or_method"),
        (c13, s13, None, "stale_or_incompatible_valuation_price_date"),
    ]
    for cid, sid, basis, expected_prefix in checks:
        params = {"security_id": str(sid), "as_of_date": "2026-03-31"}
        if basis is not None:
            params["reporting_basis"] = basis
        prof = client.get(
            f"/api/v1/securities/companies/{cid}/research-profile",
            params=params,
        ).json()
        assert prof["expected_report_outcome"] == "partial_eligible"
        assert any(expected_prefix in note for note in prof["report_readiness_notes"]), (
            f"Expected '{expected_prefix}' in {prof['report_readiness_notes']}"
        )

    # 14. Valid company remains complete_eligible
    prof14 = client.get(
        f"/api/v1/securities/companies/{c14}/research-profile",
        params={"security_id": str(s14), "as_of_date": "2026-03-31"},
    ).json()
    assert prof14["expected_report_outcome"] == "complete_eligible"
    assert prof14["report_readiness_notes"] == []

    # 1 & 2. Missing DataSource (GAP01) & Missing SourceRetrieval (GAP02)
    c1, s1, _ = _seed_complete_baseline("GAP01")
    c2, s2, _ = _seed_complete_baseline("GAP02")
    orig_get = Session.get

    def _missing_ds_get(self, entity, ident, *args, **kwargs):
        if entity is DataSource and ident == src_ok.id:
            return None
        return orig_get(self, entity, ident, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Session, "get", _missing_ds_get)
        p_ds = client.get(
            f"/api/v1/securities/companies/{c1}/research-profile",
            params={"security_id": str(s1), "as_of_date": "2026-03-31"},
        ).json()
        assert p_ds["expected_report_outcome"] == "partial_eligible"
        assert any("missing_data_source" in n for n in p_ds["report_readiness_notes"])

    def _missing_ret_get(self, entity, ident, *args, **kwargs):
        if entity is SourceRetrieval and ident == ret_ok.id:
            return None
        return orig_get(self, entity, ident, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Session, "get", _missing_ret_get)
        p_ret = client.get(
            f"/api/v1/securities/companies/{c2}/research-profile",
            params={"security_id": str(s2), "as_of_date": "2026-03-31"},
        ).json()
        assert p_ret["expected_report_outcome"] == "partial_eligible"
        assert any("missing_source_retrieval" in n for n in p_ret["report_readiness_notes"])

    # Universe coverage report consistency:
    # Complete = GAP01, GAP02, GAP09 (default basis allows standalone), GAP14 = 4
    # Partial = GAP03, GAP04, GAP05, GAP06, GAP07, GAP08, GAP10, GAP11, GAP12, GAP13 = 10
    cov = client.get(
        "/api/v1/securities/research-coverage-report",
        params={"as_of_date": "2026-03-31"},
    ).json()
    assert cov["complete_report_eligible_companies"] == 4
    assert cov["partial_report_eligible_companies"] == 10
    assert cov["legitimately_blocked_companies"] == 0


def test_t28_r1_r2_assignment_and_valuation_price_policy(
    db_and_client: tuple[Session, TestClient],
) -> None:
    """Verify T28-R1-R2 active assignment and unadjusted valuation price-policy integrity."""
    from sqlalchemy import select

    from app.sector_templates.models import SectorTemplateAssignment
    from app.securities.models import Company
    from app.valuations.models import ValuationRun

    db, client = db_and_client
    symbols = ["POL01", "POL02", "POL03", "POL04", "POL05", "POL06"]
    nse_lines = ["SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER"]
    for idx, sym in enumerate(symbols, start=1):
        nse_lines.append(f"{sym},Policy Test Co {idx} Limited,EQ,01-JAN-2020,INE3{idx:02d}A01011")
    ingest_security_master(
        db, SecurityMasterIngestRequest(exchange="NSE", csv_content="\n".join(nse_lines))
    )

    def _ids(sym: str) -> tuple[UUID, UUID]:
        m = client.get("/api/v1/securities/search", params={"q": sym}).json()["matches"][0]
        return UUID(m["company_id"]), UUID(m["security_id"])

    cos = {sym: _ids(sym) for sym in symbols}

    # Classify POL02..POL06 via analyst review + auto_assign_template
    # Leave POL01 as a legacy exact-match company with NO SectorTemplateAssignment
    p1_c, p1_s = cos["POL01"]
    db.get(Company, p1_c).sector = "Information Technology"
    db.get(Company, p1_c).industry = "IT Services"
    db.commit()

    for sym in ("POL02", "POL03", "POL04", "POL05", "POL06"):
        cid, _ = cos[sym]
        r = client.post(
            f"/api/v1/securities/companies/{cid}/classification",
            json={
                "sector": "Information Technology",
                "industry": "IT Services",
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-01-01",
                "auto_assign_template": True,
            },
        )
        assert r.status_code == 201

    op_items = [
        ("income_statement", "revenue_from_operations", Decimal("10000"), "crores"),
        ("income_statement", "other_income", Decimal("200"), "crores"),
        ("income_statement", "total_income", Decimal("10200"), "crores"),
        ("income_statement", "total_expenses", Decimal("7600"), "crores"),
        ("income_statement", "ebit", Decimal("2500"), "crores"),
        ("income_statement", "profit_before_tax", Decimal("2600"), "crores"),
        ("income_statement", "profit_after_tax", Decimal("2000"), "crores"),
        ("income_statement", "weighted_average_diluted_shares", Decimal("100"), "crores"),
        ("balance_sheet", "total_assets", Decimal("12000"), "crores"),
        ("balance_sheet", "total_liabilities", Decimal("4000"), "crores"),
        ("balance_sheet", "total_equity", Decimal("8000"), "crores"),
        ("balance_sheet", "total_equity_and_liabilities", Decimal("12000"), "crores"),
        ("balance_sheet", "total_debt", Decimal("500"), "crores"),
        ("balance_sheet", "closing_diluted_shares", Decimal("100"), "crores"),
        ("cash_flow", "operating_cash_flow", Decimal("2100"), "crores"),
        ("cash_flow", "investing_cash_flow", Decimal("-900"), "crores"),
        ("cash_flow", "financing_cash_flow", Decimal("-900"), "crores"),
        ("cash_flow", "net_change_in_cash", Decimal("300"), "crores"),
    ]
    src_ok, ret_ok, norm_ok = _seed_provenance(db, "T28-R1-R2 Permitted Source")

    def _seed_full(sym: str) -> tuple[UUID, UUID, UUID]:
        cid, sid = cos[sym]
        _seed_market_bar(
            db, security_id=sid, src=src_ok, ret=ret_ok, norm=norm_ok, close_price=Decimal("500")
        )
        pid = _seed_financials(
            db, company_id=cid, src=src_ok, ret=ret_ok, norm=norm_ok, items=op_items
        )
        assert client.post(f"/api/v1/quality/financial-periods/{pid}/validate").status_code == 200
        assert client.post(f"/api/v1/ratios/financial-periods/{pid}/calculate").status_code == 200
        val = client.post(
            f"/api/v1/valuations/companies/{cid}/calculate",
            json={"method_id": "pe", "valuation_date": "2026-03-31", "security_id": str(sid)},
        )
        assert val.status_code == 201
        assert val.json()["status"] == "calculated"
        return cid, sid, pid

    # 1. Missing active assignment (POL01)
    # 2. Assignment references wrong template (POL02)
    c2, s2, _ = _seed_full("POL02")
    a2 = db.scalars(
        select(SectorTemplateAssignment).where(
            SectorTemplateAssignment.company_id == c2,
            SectorTemplateAssignment.is_current.is_(True),
        )
    ).first()
    a2.template_id = "lender_nbfc"
    db.commit()

    # 3. Valuation references stale/different assignment (POL03)
    c3, s3, _ = _seed_full("POL03")
    a3_old = db.scalars(
        select(SectorTemplateAssignment).where(
            SectorTemplateAssignment.company_id == c3,
            SectorTemplateAssignment.is_current.is_(True),
        )
    ).first()
    a3_old.is_current = False
    db.flush()
    a3_new = SectorTemplateAssignment(
        company_id=c3,
        template_id="non_financial_operating_company",
        template_definition_version=a3_old.template_definition_version,
        template_revision=a3_old.template_revision,
        template_snapshot_json=a3_old.template_snapshot_json,
        assignment_reason="Reassigned for T28-R1-R2 test",
        effective_date=date(2026, 2, 1),
        assigned_by="analyst",
        assignment_source="manual",
        is_current=True,
    )
    db.add(a3_new)
    db.commit()

    # 4. Valuation uses split_bonus_adjusted policy (POL04)
    c4, s4, _ = _seed_full("POL04")
    v4 = db.scalars(select(ValuationRun).where(ValuationRun.company_id == c4)).first()
    v4.adjustment_policy = "split_bonus_adjusted"
    db.commit()

    # 5. Valuation uses total_return_adjusted policy (POL05)
    c5, s5, _ = _seed_full("POL05")
    v5 = db.scalars(select(ValuationRun).where(ValuationRun.company_id == c5)).first()
    v5.adjustment_policy = "total_return_adjusted"
    db.commit()

    # 6. Valid active assignment and unadjusted valuation (POL06)
    c6, s6, _ = _seed_full("POL06")

    # Verify /research-profile outcomes and reasons
    p1 = client.get(
        f"/api/v1/securities/companies/{p1_c}/research-profile",
        params={"security_id": str(p1_s), "as_of_date": "2026-03-31"},
    ).json()
    assert p1["expected_report_outcome"] == "blocked"
    assert any(
        "missing_template_assignment" in n
        or "template_assignment_pending" in n
        or "persisted reviewed record" in n
        for n in p1["report_readiness_notes"]
    )

    p2 = client.get(
        f"/api/v1/securities/companies/{c2}/research-profile",
        params={"security_id": str(s2), "as_of_date": "2026-03-31"},
    ).json()
    assert p2["expected_report_outcome"] == "blocked"
    assert any(
        "mismatched_template_assignment" in n or "template assignment" in n.lower()
        for n in p2["report_readiness_notes"]
    )
    from app.securities.enrichment import _evaluate_company_readiness

    c2_outcome, c2_reasons = _evaluate_company_readiness(
        db,
        company=db.get(Company, c2),
        onboarding_state="research_ready",
        template_id="non_financial_operating_company",
        blocking_reason=None,
        target_security_id=s2,
        as_of_date=date(2026, 3, 31),
    )
    assert c2_outcome == "blocked"
    assert any("mismatched_template_assignment" in n for n in c2_reasons)

    p3 = client.get(
        f"/api/v1/securities/companies/{c3}/research-profile",
        params={"security_id": str(s3), "as_of_date": "2026-03-31"},
    ).json()
    assert p3["expected_report_outcome"] == "partial_eligible"
    assert any(
        "incompatible_valuation_template_or_method" in n for n in p3["report_readiness_notes"]
    )

    for cx, sx in ((c4, s4), (c5, s5)):
        px = client.get(
            f"/api/v1/securities/companies/{cx}/research-profile",
            params={"security_id": str(sx), "as_of_date": "2026-03-31"},
        ).json()
        assert px["expected_report_outcome"] == "partial_eligible"
        assert any(
            "incompatible_valuation_adjustment_policy" in n for n in px["report_readiness_notes"]
        )

    p6 = client.get(
        f"/api/v1/securities/companies/{c6}/research-profile",
        params={"security_id": str(s6), "as_of_date": "2026-03-31"},
    ).json()
    assert p6["expected_report_outcome"] == "complete_eligible"
    assert p6["report_readiness_notes"] == []

    # Verify /research-coverage-report aggregate counts:
    # Complete = POL06 (1), Partial = POL03, POL04, POL05 (3), Blocked = POL01, POL02 (2)
    cov = client.get(
        "/api/v1/securities/research-coverage-report",
        params={"as_of_date": "2026-03-31"},
    ).json()
    assert cov["complete_report_eligible_companies"] == 1
    assert cov["partial_report_eligible_companies"] == 3
    assert cov["legitimately_blocked_companies"] == 2
