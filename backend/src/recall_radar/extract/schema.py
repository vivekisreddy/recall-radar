"""The strict output schema. Claude's structured outputs guarantee the response parses into
`Extraction`; grounding.py then checks the *content* against the source text."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "extract-v1"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LotCode(_Strict):
    lot: str = Field(description="Lot, batch or serial code exactly as printed in the notice.")
    expires: str | None = Field(
        default=None,
        description="Expiration or best-by date for this lot, YYYY-MM-DD or YYYY-MM, if given.",
    )


class DateRange(_Strict):
    kind: Literal["manufactured", "sold", "best_by", "expiration"]
    start: str | None = Field(default=None, description="YYYY-MM-DD or YYYY-MM")
    end: str | None = Field(default=None, description="YYYY-MM-DD or YYYY-MM")


class ExtractedProduct(_Strict):
    brand: str | None = Field(default=None, description="Brand on the product, not the retailer.")
    product_name: str = Field(description="Short product name, e.g. 'Venus Simply3 razor'.")
    model_numbers: list[str] = Field(
        default_factory=list,
        description="Model, item, style, SKU or part numbers, copied exactly as written.",
    )
    upcs: list[str] = Field(
        default_factory=list, description="UPC/GTIN barcodes, digits as written (spaces allowed)."
    )
    lot_codes: list[LotCode] = Field(default_factory=list)
    date_ranges: list[DateRange] = Field(default_factory=list)


class Extraction(_Strict):
    products: list[ExtractedProduct] = Field(
        description="One entry per distinct recalled product. Empty if none is identifiable."
    )
    severity: Literal["critical", "high", "medium", "low"] | None = Field(
        default=None,
        description=(
            "critical: risk of death or serious injury (fire, suffocation, strangulation, "
            "Class I). high: serious injury possible. medium: injury unlikely to be serious. "
            "low: minimal risk or labeling-only issues."
        ),
    )
