"""The strict shape the LLM must return for one recall, validated before anything is stored."""

from pydantic import BaseModel, Field


class LotCode(BaseModel):
    lot: str
    exp: str | None = Field(None, description="Expiry date, YYYY-MM-DD, if the text gives one")


class DateRange(BaseModel):
    kind: str = Field(description="best_by, manufactured, sold or expiry")
    from_: str | None = Field(None, alias="from", description="YYYY-MM-DD")
    to: str | None = Field(None, description="YYYY-MM-DD")


class ExtractedProduct(BaseModel):
    brand: str | None = None
    product_name: str | None = None
    model_number: str | None = None
    upc: str | None = None
    ndc: str | None = None
    udi: str | None = None
    lot_codes: list[LotCode] = []
    date_ranges: list[DateRange] = []


class Extraction(BaseModel):
    products: list[ExtractedProduct]


def tool_input_schema() -> dict:
    """JSON schema handed to the model as the only tool it may call."""
    return Extraction.model_json_schema(by_alias=True)
