"""Pydantic schemas for corporate actions and adjusted-price endpoints."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.securities.schemas import ExchangeCode

ActionType = Literal["SPLIT", "BONUS", "DIVIDEND", "RIGHTS", "OTHER"]
VerificationStatus = Literal["verified", "unverified", "rejected"]
TargetAdjustmentPolicy = Literal["split_bonus_adjusted", "total_return_adjusted"]


class CorporateActionCreate(BaseModel):
    """Request payload to register a normalized corporate action with provenance."""

    security_id: UUID
    data_source_id: UUID
    action_type: ActionType
    announcement_date: date | None = None
    ex_date: date
    record_date: date | None = None
    ratio_numerator: Decimal | None = Field(default=None, gt=0)
    ratio_denominator: Decimal | None = Field(default=None, gt=0)
    cash_amount: Decimal | None = Field(default=None, gt=0)
    offer_price: Decimal | None = Field(default=None, gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    verification_status: VerificationStatus = "unverified"
    source_reference: str | None = Field(default=None, max_length=512)
    published_at: datetime | None = None
    raw_payload_text: str | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def validate_action_fields(self) -> "CorporateActionCreate":
        if self.action_type in ("SPLIT", "BONUS"):
            if self.ratio_numerator is None or self.ratio_denominator is None:
                raise ValueError(
                    f"{self.action_type} requires ratio_numerator and ratio_denominator"
                )
        elif self.action_type == "DIVIDEND":
            if self.cash_amount is None:
                raise ValueError("DIVIDEND requires cash_amount")
        elif self.action_type == "RIGHTS":
            if (
                self.ratio_numerator is None
                or self.ratio_denominator is None
                or self.offer_price is None
            ):
                raise ValueError(
                    "RIGHTS requires ratio_numerator, ratio_denominator, and offer_price"
                )
        if self.announcement_date and self.announcement_date > self.ex_date:
            raise ValueError("announcement_date cannot follow ex_date")
        return self


class CorporateActionRead(BaseModel):
    """Serialized corporate action record."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    security_id: UUID
    exchange: ExchangeCode
    action_type: ActionType
    announcement_date: date | None
    ex_date: date
    record_date: date | None
    ratio_numerator: Decimal | None
    ratio_denominator: Decimal | None
    cash_amount: Decimal | None
    offer_price: Decimal | None
    currency: str
    unit: str
    verification_status: VerificationStatus
    data_source_id: UUID
    retrieval_id: UUID
    normalized_record_id: UUID
    notes: str | None
    created_at: datetime


class AdjustSeriesRequest(BaseModel):
    """Request to compute and store backward-adjusted OHLCV bars."""

    security_id: UUID
    data_source_id: UUID
    target_policy: TargetAdjustmentPolicy = "split_bonus_adjusted"


class AdjustSeriesResponse(BaseModel):
    """Result summary of deterministic corporate-action price/volume adjustment."""

    security_id: UUID
    data_source_id: UUID
    target_policy: TargetAdjustmentPolicy
    adjusted_bars: int
    unchanged_bars: int
    applied_action_ids: list[UUID]
    warnings: list[str]
    retrieval_id: UUID | None
    normalized_record_id: UUID | None
