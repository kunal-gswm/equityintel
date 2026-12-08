"""Deterministic corporate-action registration and adjusted-price calculation."""

import json
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.corporate_actions.models import CorporateAction, MarketObservationAdjustment
from app.corporate_actions.schemas import (
    AdjustSeriesRequest,
    AdjustSeriesResponse,
    CorporateActionCreate,
)
from app.market_data.models import MarketObservation
from app.provenance import service as provenance_service
from app.provenance.schemas import NormalizedRecordCreate, RawPayloadCreate, SourceRetrievalCreate
from app.securities.models import Security
from app.securities.service import ConflictError, NotFoundError, ValidationDomainError

_PRICE_QUANT = Decimal("0.0001")
_VOL_QUANT = Decimal("1")


def register_corporate_action(
    db: Session,
    payload: CorporateActionCreate,
) -> CorporateAction:
    """Register a normalized corporate action with T06 provenance in one transaction."""
    security = db.get(Security, payload.security_id)
    if security is None:
        raise NotFoundError(f"security {payload.security_id} not found")

    source = provenance_service.get_data_source(db, payload.data_source_id)
    if source.licensing_status == "prohibited":
        raise ValidationDomainError(
            f"cannot record corporate action from prohibited source '{source.provider_name}'"
        )

    raw_text = payload.raw_payload_text or json.dumps(
        payload.model_dump(mode="json", exclude={"raw_payload_text"}),
        sort_keys=True,
    )
    unit = "INR_PER_SHARE" if payload.action_type == "DIVIDEND" else "SHARES_RATIO"

    retrieval_read = provenance_service.record_retrieval(
        db,
        SourceRetrievalCreate(
            data_source_id=payload.data_source_id,
            security_id=payload.security_id,
            published_at=payload.published_at,
            retrieval_status="succeeded",
            source_reference=payload.source_reference,
            metadata_json={"operation": "corporate_action_registration"},
            raw_payload=RawPayloadCreate(content_type="application/json", raw_content=raw_text),
        ),
        commit=False,
    )
    assert retrieval_read.raw_payload_id is not None

    norm_record = provenance_service.create_normalized_record(
        db,
        NormalizedRecordCreate(
            data_source_id=payload.data_source_id,
            retrieval_id=retrieval_read.id,
            raw_payload_id=retrieval_read.raw_payload_id,
            security_id=payload.security_id,
            record_domain="corporate_action",
            transformation_id="corp_action.v1",
            normalization_status="normalized",
            normalized_data_json={
                "action_type": payload.action_type,
                "ex_date": payload.ex_date.isoformat(),
                "verification_status": payload.verification_status,
            },
        ),
        commit=False,
    )

    action = CorporateAction(
        security_id=security.id,
        exchange=security.exchange,
        action_type=payload.action_type,
        announcement_date=payload.announcement_date,
        ex_date=payload.ex_date,
        record_date=payload.record_date,
        ratio_numerator=payload.ratio_numerator,
        ratio_denominator=payload.ratio_denominator,
        cash_amount=payload.cash_amount,
        offer_price=payload.offer_price,
        currency=payload.currency.upper(),
        unit=unit,
        verification_status=payload.verification_status,
        data_source_id=source.id,
        retrieval_id=retrieval_read.id,
        normalized_record_id=norm_record.id,
        notes=payload.notes,
    )
    db.add(action)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            f"corporate action ({payload.action_type} on {payload.ex_date}) "
            "already exists for this security"
        ) from exc
    db.refresh(action)
    return action


def list_corporate_actions(
    db: Session,
    security_id: UUID,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[CorporateAction]:
    """List corporate actions for a security, optionally filtered by ex-date range."""
    if start_date and end_date and end_date < start_date:
        raise ValidationDomainError("end_date cannot precede start_date")
    if db.get(Security, security_id) is None:
        raise NotFoundError(f"security {security_id} not found")

    stmt = (
        select(CorporateAction)
        .where(CorporateAction.security_id == security_id)
        .order_by(CorporateAction.ex_date.asc(), CorporateAction.action_type.asc())
    )
    if start_date is not None:
        stmt = stmt.where(CorporateAction.ex_date >= start_date)
    if end_date is not None:
        stmt = stmt.where(CorporateAction.ex_date <= end_date)
    return list(db.scalars(stmt).all())


def compute_action_factors(
    action: CorporateAction,
    prior_close: Decimal | None,
) -> tuple[Decimal, Decimal]:
    """Compute deterministic (price_factor, volume_factor) for a verified action."""
    if action.action_type == "SPLIT":
        if not action.ratio_numerator or not action.ratio_denominator:
            raise ValidationDomainError(f"SPLIT action {action.id} is missing ratio fields")
        price_factor = action.ratio_denominator / action.ratio_numerator
        volume_factor = action.ratio_numerator / action.ratio_denominator
        return price_factor, volume_factor

    if action.action_type == "BONUS":
        if not action.ratio_numerator or not action.ratio_denominator:
            raise ValidationDomainError(f"BONUS action {action.id} is missing ratio fields")
        total_shares = action.ratio_denominator + action.ratio_numerator
        price_factor = action.ratio_denominator / total_shares
        volume_factor = total_shares / action.ratio_denominator
        return price_factor, volume_factor

    if action.action_type == "DIVIDEND":
        if action.cash_amount is None:
            raise ValidationDomainError(f"DIVIDEND action {action.id} is missing cash_amount")
        if prior_close is None:
            raise ValidationDomainError(
                f"DIVIDEND on {action.ex_date} requires a prior unadjusted close price"
            )
        if action.cash_amount >= prior_close:
            raise ValidationDomainError(
                f"DIVIDEND cash_amount ({action.cash_amount}) >= prior close ({prior_close})"
            )
        price_factor = (prior_close - action.cash_amount) / prior_close
        return price_factor, Decimal("1")

    if action.action_type == "RIGHTS":
        if (
            not action.ratio_numerator
            or not action.ratio_denominator
            or action.offer_price is None
        ):
            raise ValidationDomainError(f"RIGHTS action {action.id} is missing required fields")
        if prior_close is None:
            raise ValidationDomainError(
                f"RIGHTS on {action.ex_date} requires a prior unadjusted close price"
            )
        if action.offer_price >= prior_close:
            raise ValidationDomainError(
                f"RIGHTS offer_price ({action.offer_price}) >= prior close ({prior_close}); "
                "at-the-money or out-of-the-money rights cannot be auto-adjusted"
            )
        total_shares = action.ratio_denominator + action.ratio_numerator
        terp = (
            action.ratio_denominator * prior_close + action.ratio_numerator * action.offer_price
        ) / total_shares
        price_factor = terp / prior_close
        return price_factor, Decimal("1")

    raise ValidationDomainError(
        f"corporate action type '{action.action_type}' is not supported for auto-adjustment"
    )


def apply_corporate_actions(
    db: Session,
    payload: AdjustSeriesRequest,
) -> AdjustSeriesResponse:
    """Derive backward-adjusted OHLCV bars from unadjusted observations atomically."""
    security = db.get(Security, payload.security_id)
    if security is None:
        raise NotFoundError(f"security {payload.security_id} not found")
    source = provenance_service.get_data_source(db, payload.data_source_id)

    unadjusted_bars = list(
        db.scalars(
            select(MarketObservation)
            .where(
                MarketObservation.security_id == security.id,
                MarketObservation.data_source_id == source.id,
                MarketObservation.adjustment_policy == "unadjusted",
            )
            .order_by(MarketObservation.trading_date.asc())
        ).all()
    )
    if not unadjusted_bars:
        raise NotFoundError(
            f"no unadjusted observations found for security {security.id} and source {source.id}"
        )

    all_actions = list(
        db.scalars(
            select(CorporateAction)
            .where(CorporateAction.security_id == security.id)
            .order_by(CorporateAction.ex_date.asc(), CorporateAction.action_type.asc())
        ).all()
    )

    warnings: list[str] = []
    applicable_types = {"SPLIT", "BONUS", "RIGHTS"}
    if payload.target_policy == "total_return_adjusted":
        applicable_types.add("DIVIDEND")

    series_currency = unadjusted_bars[0].currency
    split_bonus_ex_dates = {
        a.ex_date
        for a in all_actions
        if a.verification_status == "verified" and a.action_type in ("SPLIT", "BONUS")
    }

    action_factors: list[tuple[CorporateAction, Decimal, Decimal]] = []
    for action in all_actions:
        if action.verification_status == "unverified":
            warnings.append(
                f"unverified {action.action_type} action on {action.ex_date} was not applied"
            )
            continue
        if action.verification_status == "rejected":
            continue
        if action.action_type == "OTHER":
            raise ValidationDomainError(
                f"verified 'OTHER' corporate action on {action.ex_date} cannot be auto-adjusted"
            )
        if action.action_type not in applicable_types:
            continue

        if action.action_type in ("DIVIDEND", "RIGHTS"):
            if action.currency.upper() != series_currency.upper():
                raise ValidationDomainError(
                    f"{action.action_type} currency ({action.currency}) does not match "
                    f"price-series currency ({series_currency})"
                )

        if action.action_type == "DIVIDEND" and action.ex_date in split_bonus_ex_dates:
            warnings.append(
                f"ambiguous same-day DIVIDEND and SPLIT/BONUS on {action.ex_date} without "
                "explicit share basis; dividend adjustment skipped"
            )
            continue

        prior_bars = [b for b in unadjusted_bars if b.trading_date < action.ex_date]
        prior_close = prior_bars[-1].close if prior_bars else None
        p_factor, v_factor = compute_action_factors(action, prior_close)
        action_factors.append((action, p_factor, v_factor))

    computed: list[
        tuple[
            MarketObservation,
            Decimal,
            Decimal,
            Decimal,
            Decimal,
            int,
            list[tuple[CorporateAction, Decimal, Decimal]],
        ]
    ] = []
    for raw_bar in unadjusted_bars:
        cum_price = Decimal("1")
        cum_vol = Decimal("1")
        applied_for_bar: list[tuple[CorporateAction, Decimal, Decimal]] = []
        for action, p_factor, v_factor in action_factors:
            if action.ex_date > raw_bar.trading_date:
                cum_price *= p_factor
                cum_vol *= v_factor
                applied_for_bar.append((action, p_factor, v_factor))

        adj_open = (raw_bar.open * cum_price).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
        adj_close = (raw_bar.close * cum_price).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
        adj_high = (raw_bar.high * cum_price).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
        adj_low = (raw_bar.low * cum_price).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
        adj_high = max(adj_high, adj_open, adj_close, adj_low)
        adj_low = min(adj_low, adj_open, adj_close)
        adj_vol = int(
            (Decimal(raw_bar.volume) * cum_vol).quantize(_VOL_QUANT, rounding=ROUND_HALF_UP)
        )
        computed.append(
            (raw_bar, adj_open, adj_high, adj_low, adj_close, adj_vol, applied_for_bar)
        )

    existing_adj = {
        row.trading_date: row
        for row in db.scalars(
            select(MarketObservation).where(
                MarketObservation.security_id == security.id,
                MarketObservation.data_source_id == source.id,
                MarketObservation.adjustment_policy == payload.target_policy,
            )
        ).all()
    }

    if len(existing_adj) == len(computed) and all(
        raw_bar.trading_date in existing_adj
        and existing_adj[raw_bar.trading_date].open == ao
        and existing_adj[raw_bar.trading_date].high == ah
        and existing_adj[raw_bar.trading_date].low == al
        and existing_adj[raw_bar.trading_date].close == ac
        and existing_adj[raw_bar.trading_date].volume == av
        for raw_bar, ao, ah, al, ac, av, _ in computed
    ):
        return AdjustSeriesResponse(
            security_id=security.id,
            data_source_id=source.id,
            target_policy=payload.target_policy,
            adjusted_bars=0,
            unchanged_bars=len(computed),
            applied_action_ids=[a.id for a, _, _ in action_factors],
            warnings=warnings,
            retrieval_id=None,
            normalized_record_id=None,
        )

    retrieval_read = provenance_service.record_retrieval(
        db,
        SourceRetrievalCreate(
            data_source_id=source.id,
            security_id=security.id,
            retrieval_status="succeeded",
            metadata_json={
                "derived_operation": "corporate_action_adjustment",
                "target_policy": payload.target_policy,
            },
            raw_payload=RawPayloadCreate(
                content_type="application/json",
                raw_content=json.dumps(
                    {
                        "target_policy": payload.target_policy,
                        "applied_action_ids": [str(a.id) for a, _, _ in action_factors],
                    },
                    sort_keys=True,
                ),
            ),
        ),
        commit=False,
    )
    assert retrieval_read.raw_payload_id is not None

    norm_record = provenance_service.create_normalized_record(
        db,
        NormalizedRecordCreate(
            data_source_id=source.id,
            retrieval_id=retrieval_read.id,
            raw_payload_id=retrieval_read.raw_payload_id,
            security_id=security.id,
            record_domain="market_price",
            transformation_id=f"corp_adj_{payload.target_policy}.v1",
            normalization_status="normalized",
            normalized_data_json={
                "target_policy": payload.target_policy,
                "bar_count": len(computed),
                "applied_action_count": len(action_factors),
            },
            notes="; ".join(warnings) if warnings else None,
        ),
        commit=False,
    )

    if existing_adj:
        db.execute(
            delete(MarketObservation).where(
                MarketObservation.security_id == security.id,
                MarketObservation.data_source_id == source.id,
                MarketObservation.adjustment_policy == payload.target_policy,
            )
        )
        db.flush()

    for raw_bar, ao, ah, al, ac, av, applied_for_bar in computed:
        adj_obs = MarketObservation(
            security_id=security.id,
            data_source_id=source.id,
            retrieval_id=retrieval_read.id,
            normalized_record_id=norm_record.id,
            trading_date=raw_bar.trading_date,
            open=ao,
            high=ah,
            low=al,
            close=ac,
            volume=av,
            currency=raw_bar.currency,
            price_unit=raw_bar.price_unit,
            adjustment_policy=payload.target_policy,
            retrieved_at=datetime.now(UTC),
        )
        db.add(adj_obs)
        db.flush()

        if applied_for_bar:
            for action, p_factor, v_factor in applied_for_bar:
                db.add(
                    MarketObservationAdjustment(
                        adjusted_observation_id=adj_obs.id,
                        source_observation_id=raw_bar.id,
                        corporate_action_id=action.id,
                        price_factor=p_factor.quantize(Decimal("0.0000000001")),
                        volume_factor=v_factor.quantize(Decimal("0.0000000001")),
                    )
                )
        else:
            db.add(
                MarketObservationAdjustment(
                    adjusted_observation_id=adj_obs.id,
                    source_observation_id=raw_bar.id,
                    corporate_action_id=None,
                    price_factor=Decimal("1.0000000000"),
                    volume_factor=Decimal("1.0000000000"),
                )
            )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            "adjusted observation persistence failed due to integrity conflict"
        ) from exc
    except Exception:
        db.rollback()
        raise

    return AdjustSeriesResponse(
        security_id=security.id,
        data_source_id=source.id,
        target_policy=payload.target_policy,
        adjusted_bars=len(computed),
        unchanged_bars=0,
        applied_action_ids=[a.id for a, _, _ in action_factors],
        warnings=warnings,
        retrieval_id=retrieval_read.id,
        normalized_record_id=norm_record.id,
    )
