"""Response shapes. Kept separate from the database models so the API contract is explicit."""

import re
import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from recall_radar.core.identifiers import normalize_upc
from recall_radar.models import MatchStatus, RecallSource, Severity


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class RecallSummary(_Out):
    id: uuid.UUID
    source: RecallSource
    source_id: str
    title: str
    hazard: str | None
    category: str | None
    severity: Severity | None
    recall_date: date | None
    image_url: str | None


class VehicleOut(_Out):
    make: str
    model: str
    model_year: int
    applies_to: str | None


class RecallProductOut(_Out):
    brand: str | None
    product_name: str | None
    model_number: str | None
    upc: str | None
    lot_codes: list | None
    date_ranges: list | None


class RecallDetail(RecallSummary):
    event_id: str | None
    remedy: str | None
    url: str | None
    products: list[RecallProductOut]
    vehicles: list[VehicleOut]


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class SourceCount(BaseModel):
    source: RecallSource
    recalls: int


class Stats(BaseModel):
    total: int
    by_source: list[SourceCount]


class Health(BaseModel):
    status: str
    database: str
    version: str


# --- auth ---------------------------------------------------------------


class SignupIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str | None = Field(default=None, max_length=80)


class Token(BaseModel):
    """OAuth2-compatible token response (what the /docs Authorize button expects)."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds


class UserOut(_Out):
    id: uuid.UUID
    email: str
    display_name: str | None
    alert_email: bool
    created_at: datetime


# --- inventory ----------------------------------------------------------


class ItemIn(BaseModel):
    """Something the user owns. Identifiers are cleaned up here so matching can compare them."""

    nickname: str | None = Field(default=None, max_length=80)
    brand: str | None = Field(default=None, max_length=80)
    model_number: str | None = Field(default=None, max_length=80)
    serial_or_lot: str | None = Field(default=None, max_length=80)
    upc: str | None = Field(default=None, max_length=32)
    vin: str | None = Field(default=None, max_length=32)
    vehicle_make: str | None = Field(default=None, max_length=64)
    vehicle_model: str | None = Field(default=None, max_length=128)
    vehicle_year: int | None = Field(default=None, ge=1900, le=2100)
    purchased_on: date | None = None

    @field_validator("*", mode="before")
    @classmethod
    def _blank_is_missing(cls, value: object) -> object:
        if isinstance(value, str):
            return value.replace("\x00", "").strip() or None  # Postgres text can't hold NUL
        return value

    @field_validator("upc")
    @classmethod
    def _clean_upc(cls, value: str | None) -> str | None:
        if value and (re.search(r"[^\d\s-]", value) or not normalize_upc(value)):
            raise ValueError("A UPC is the 8 to 14 digit number under the barcode")
        return normalize_upc(value)

    @field_validator("vin")
    @classmethod
    def _clean_vin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        vin = re.sub(r"[\s-]", "", value).upper()
        if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
            raise ValueError("A VIN is 17 letters and digits, without I, O or Q")
        return vin

    @field_validator("vehicle_make", "vehicle_model")
    @classmethod
    def _upper(cls, value: str | None) -> str | None:
        return value.upper() if value else None  # recall_vehicles stores these in capitals

    @model_validator(mode="after")
    def _enough_to_match(self) -> "ItemIn":
        vehicle = (self.vehicle_make, self.vehicle_model, self.vehicle_year)
        if (any(vehicle) or self.vin) and not all(vehicle):
            raise ValueError("A vehicle needs its make, model and year")
        if not (self.brand or self.model_number or self.upc or all(vehicle)):
            raise ValueError("Add a brand, a model number, a UPC or a vehicle")
        return self


class ItemOut(_Out):
    id: uuid.UUID
    nickname: str | None
    brand: str | None
    model_number: str | None
    serial_or_lot: str | None
    upc: str | None
    vin: str | None
    vehicle_make: str | None
    vehicle_model: str | None
    vehicle_year: int | None
    purchased_on: date | None
    created_at: datetime


# --- matches ------------------------------------------------------------


class MatchOut(BaseModel):
    """A recall that applies to one of the user's items, and why we think so."""

    id: uuid.UUID
    confidence: float
    reasons: dict
    status: MatchStatus
    created_at: datetime
    item: ItemOut
    recall: RecallSummary
