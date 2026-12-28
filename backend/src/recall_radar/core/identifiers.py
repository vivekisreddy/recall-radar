"""Normalisers for product identifiers. Both sides of a match (recall and user item) go through
the same function, so "XJ-200 b" on a label and "XJ200B" in a recall notice compare equal."""

import re


def normalize_model(value: str | None) -> str | None:
    """'7927-OZ1' -> '7927OZ1', 'xj-200 b' -> 'XJ200B'. Empty input -> None."""
    if not value:
        return None
    norm = re.sub(r"[^A-Z0-9]", "", value.upper())
    return norm or None


# What people call a make -> how NHTSA spells it.
_MAKE_ALIASES = {
    "CHEVY": "CHEVROLET",
    "LANDROVER": "LAND ROVER",
    "MERCEDES": "MERCEDES-BENZ",
    "ROLLSROYCE": "ROLLS-ROYCE",
    "VW": "VOLKSWAGEN",
}


def make_spellings(make: str) -> set[str]:
    """The ways NHTSA may have written this make: 'mercedes' -> {'MERCEDES-BENZ', 'MERCEDES BENZ'}.

    NHTSA itself uses both spaces and hyphens for some makes.
    """
    make = " ".join(make.upper().split())
    make = _MAKE_ALIASES.get(make, make)
    return {make, make.replace("-", " "), make.replace(" ", "-")}


def normalize_upc(value: str | None) -> str | None:
    """'0 75465 11111 0' -> '075465111110'.

    Keeps 8-14 digit codes (UPC-E, UPC-A, EAN-13, GTIN-14); anything else returns None.
    """
    if not value:
        return None
    digits = re.sub(r"\D", "", value)
    return digits if 8 <= len(digits) <= 14 else None
