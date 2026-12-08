"""Tests for company and security master models, constraints, and search API."""

from collections.abc import Generator
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.main import create_app
from app.securities.models import Company, IsinIssuer, Security, SecuritySymbolHistory


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_securities.db"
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


def test_dual_listed_issuer_nse_and_bse_shares_company_identity(client: TestClient) -> None:
    company_resp = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": "Reliance Industries Limited",
            "common_name": "Reliance Industries",
            "cin": "L17110MH1973PLC019786",
            "sector": "Energy",
            "industry": "Oil & Gas",
        },
    )
    assert company_resp.status_code == 201
    company_id = company_resp.json()["id"]

    nse_resp = client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "isin": "INE002A01018",
            "exchange": "NSE",
            "symbol": "RELIANCE",
            "series": "EQ",
            "security_type": "EQUITY",
            "listing_status": "ACTIVE",
        },
    )
    assert nse_resp.status_code == 201

    bse_resp = client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "isin": "INE002A01018",
            "exchange": "BSE",
            "symbol": "RELIANCE",
            "bse_security_code": "500325",
            "series": "A",
            "security_type": "EQUITY",
            "listing_status": "ACTIVE",
        },
    )
    assert bse_resp.status_code == 201
    assert nse_resp.json()["company_id"] == bse_resp.json()["company_id"] == company_id


def test_prevents_duplicate_issuer_for_same_isin(client: TestClient) -> None:
    c1 = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Infosys Limited", "common_name": "Infosys"},
    ).json()["id"]
    c2 = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Infosys Duplicate", "common_name": "Infosys Dup"},
    ).json()["id"]

    r1 = client.post(
        "/api/v1/securities",
        json={
            "company_id": c1,
            "isin": "INE009A01021",
            "exchange": "NSE",
            "symbol": "INFY",
            "series": "EQ",
        },
    )
    assert r1.status_code == 201

    r2 = client.post(
        "/api/v1/securities",
        json={
            "company_id": c2,
            "isin": "INE009A01021",
            "exchange": "BSE",
            "symbol": "INFY",
            "bse_security_code": "500209",
            "series": "A",
        },
    )
    assert r2.status_code == 409


def test_search_resolves_by_isin_bse_code_symbol_and_name(client: TestClient) -> None:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Tata Consultancy Services Limited", "common_name": "TCS"},
    ).json()["id"]
    nse_id = client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "isin": "INE467B01029",
            "exchange": "NSE",
            "symbol": "TCS",
            "series": "EQ",
        },
    ).json()["id"]
    bse_id = client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "isin": "INE467B01029",
            "exchange": "BSE",
            "symbol": "TCS",
            "bse_security_code": "532540",
            "series": "A",
        },
    ).json()["id"]

    # Ambiguous when searching by ISIN or symbol across NSE + BSE
    by_isin = client.get("/api/v1/securities/search", params={"q": "INE467B01029"}).json()
    assert by_isin["resolution_status"] == "ambiguous"
    assert {m["security_id"] for m in by_isin["matches"]} == {nse_id, bse_id}

    # Exact when searching by BSE security code
    by_bse_code = client.get("/api/v1/securities/search", params={"q": "532540"}).json()
    assert by_bse_code["resolution_status"] == "exact"
    assert by_bse_code["matches"][0]["security_id"] == bse_id
    assert by_bse_code["matches"][0]["match_reason"] == "bse_code_exact"

    # Ambiguous when searching by company name across two listings
    by_name = client.get("/api/v1/securities/search", params={"q": "Consultancy"}).json()
    assert by_name["resolution_status"] == "ambiguous"
    assert len(by_name["matches"]) == 2

    # Not found
    missing = client.get("/api/v1/securities/search", params={"q": "NONEXISTENT"}).json()
    assert missing["resolution_status"] == "not_found"
    assert missing["matches"] == []


def test_symbol_change_updates_active_symbol_and_remains_searchable(client: TestClient) -> None:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Eternal Limited", "common_name": "Eternal"},
    ).json()["id"]
    sec_id = client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "isin": "INE758T01015",
            "exchange": "NSE",
            "symbol": "ZOMATO",
            "series": "EQ",
        },
    ).json()["id"]

    change_resp = client.post(
        f"/api/v1/securities/{sec_id}/symbol-changes",
        json={
            "new_symbol": "ETERNAL",
            "effective_date": "2025-04-09",
            "reason": "Corporate rebranding",
        },
    )
    assert change_resp.status_code == 200
    detail = change_resp.json()
    assert detail["symbol"] == "ETERNAL"
    assert len(detail["symbol_history"]) == 1
    assert detail["symbol_history"][0]["old_symbol"] == "ZOMATO"
    assert detail["symbol_history"][0]["new_symbol"] == "ETERNAL"

    # Searching old symbol still resolves the security
    old_search = client.get("/api/v1/securities/search", params={"q": "ZOMATO"}).json()
    assert old_search["resolution_status"] == "exact"
    assert old_search["matches"][0]["symbol"] == "ETERNAL"
    assert old_search["matches"][0]["match_reason"] == "historical_symbol"


def test_database_uniqueness_and_referential_constraints(db_session: Session) -> None:
    c1 = Company(
        legal_name="HDFC Bank Limited",
        common_name="HDFC Bank",
        cin="L65920MH1994PLC080618",
    )
    db_session.add(c1)
    db_session.commit()

    # Duplicate CIN rejected
    c_dup_cin = Company(legal_name="Other", common_name="Other", cin="L65920MH1994PLC080618")
    db_session.add(c_dup_cin)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Invalid foreign key rejected
    orphan = Security(
        company_id=uuid4(),
        isin="INE040A01034",
        exchange="NSE",
        symbol="HDFCBANK",
        series="EQ",
    )
    db_session.add(orphan)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # BSE without bse_security_code rejected by CHECK constraint
    bse_missing_code = Security(
        company_id=c1.id,
        isin="INE040A01034",
        exchange="BSE",
        symbol="HDFCBANK",
        bse_security_code=None,
        series="A",
    )
    db_session.add(bse_missing_code)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Valid NSE listing (with authoritative IsinIssuer mapping)
    db_session.add(IsinIssuer(isin="INE040A01034", company_id=c1.id))
    db_session.flush()
    nse = Security(
        company_id=c1.id,
        isin="INE040A01034",
        exchange="NSE",
        symbol="HDFCBANK",
        series="EQ",
    )
    db_session.add(nse)
    db_session.commit()

    # Cross-exchange ISIN -> different company rejected at DB level (composite FK)
    c2 = Company(legal_name="Second Corp", common_name="Second Corp")
    db_session.add(c2)
    db_session.commit()
    db_session.add(
        Security(
            company_id=c2.id,
            isin="INE040A01034",
            exchange="BSE",
            symbol="HDFCBANK",
            bse_security_code="500180",
            series="A",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # NSE with bse_security_code rejected by CHECK constraint
    db_session.add(IsinIssuer(isin="INE040A01088", company_id=c1.id))
    db_session.flush()
    db_session.add(
        Security(
            company_id=c1.id,
            isin="INE040A01088",
            exchange="NSE",
            symbol="HDFC2",
            bse_security_code="500181",
            series="EQ",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # delisting_date < listing_date rejected by CHECK constraint
    db_session.add(IsinIssuer(isin="INE040A01077", company_id=c1.id))
    db_session.flush()
    db_session.add(
        Security(
            company_id=c1.id,
            isin="INE040A01077",
            exchange="NSE",
            symbol="HDFC3",
            series="EQ",
            listing_date=date(2020, 1, 10),
            delisting_date=date(2020, 1, 9),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Duplicate (exchange, symbol, series) rejected
    db_session.add(IsinIssuer(isin="INE040A01099", company_id=c1.id))
    db_session.flush()
    dup_sym = Security(
        company_id=c1.id,
        isin="INE040A01099",
        exchange="NSE",
        symbol="HDFCBANK",
        series="EQ",
    )
    db_session.add(dup_sym)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Symbol history with old_symbol == new_symbol rejected by CHECK constraint
    bad_hist = SecuritySymbolHistory(
        security_id=nse.id,
        old_symbol="HDFCBANK",
        new_symbol="HDFCBANK",
        effective_date=date(2025, 1, 1),
    )
    db_session.add(bad_hist)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Deleting company with active security restricted by ON DELETE RESTRICT
    with pytest.raises(IntegrityError):
        db_session.execute(delete(Company).where(Company.id == c1.id))
        db_session.commit()
    db_session.rollback()


def test_search_escapes_like_wildcards(client: TestClient) -> None:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Wipro Limited", "common_name": "Wipro"},
    ).json()["id"]
    client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "isin": "INE075A01022",
            "exchange": "NSE",
            "symbol": "WIPRO",
            "series": "EQ",
        },
    )

    for wildcard in ("%", "_", "\\%"):
        resp = client.get("/api/v1/securities/search", params={"q": wildcard})
        assert resp.status_code == 200
        assert resp.json()["resolution_status"] == "not_found"
        assert resp.json()["matches"] == []


def test_duplicate_company_without_cin_requires_explicit_resolution(client: TestClient) -> None:
    payload = {"legal_name": "Marico Limited", "common_name": "Marico"}
    first = client.post("/api/v1/securities/companies", json=payload)
    assert first.status_code == 201

    duplicate = client.post("/api/v1/securities/companies", json=payload)
    assert duplicate.status_code == 409

    explicit = client.post(
        "/api/v1/securities/companies",
        json={**payload, "allow_duplicate_name": True},
    )
    assert explicit.status_code == 201
    assert explicit.json()["id"] != first.json()["id"]


def test_symbol_change_collision_returns_conflict_and_preserves_symbol(client: TestClient) -> None:
    c1 = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Alpha Limited", "common_name": "Alpha"},
    ).json()["id"]
    c2 = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Beta Limited", "common_name": "Beta"},
    ).json()["id"]

    sec1 = client.post(
        "/api/v1/securities",
        json={
            "company_id": c1,
            "isin": "INE111A01011",
            "exchange": "NSE",
            "symbol": "ALPHA",
            "series": "EQ",
        },
    ).json()["id"]
    client.post(
        "/api/v1/securities",
        json={
            "company_id": c2,
            "isin": "INE222A01011",
            "exchange": "NSE",
            "symbol": "BETA",
            "series": "EQ",
        },
    )

    collision = client.post(
        f"/api/v1/securities/{sec1}/symbol-changes",
        json={"new_symbol": "BETA", "effective_date": "2026-01-01"},
    )
    assert collision.status_code == 409

    detail = client.get(f"/api/v1/securities/{sec1}").json()
    assert detail["symbol"] == "ALPHA"
    assert detail["symbol_history"] == []
