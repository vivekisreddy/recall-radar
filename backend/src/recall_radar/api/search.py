"""Recall search: one text box covering campaign numbers, words, vehicles, model numbers and UPCs.

A recall matches when the whole query matches in any one of those places, so "jeep wrangler 2021"
has to be a single make/model/year row, not a 2020 Wrangler plus a 2021 Compass.
"""

import re

from sqlalchemy import Select, func, literal_column, or_, select, union_all

from recall_radar.core.identifiers import normalize_model, normalize_upc
from recall_radar.models import Recall, RecallProduct, RecallVehicle
from recall_radar.models.recall import PRODUCT_TSV, RECALL_TSV, VEHICLE_TSV

_MIN_MODEL_LENGTH = 4  # shorter fragments match far too many model numbers


def _matches(tsv: str, config: str, q: str):
    return literal_column(tsv).op("@@")(func.websearch_to_tsquery(literal_column(config), q))


def search_recalls(query: Select, q: str) -> Select:
    """Narrow a select of Recall to the rows matching q."""
    model = normalize_model(q)
    unhyphenated = re.sub(r"(?<=\w)-(?=\w)", "", q)  # "rav-4" finds "RAV4"
    product = [_matches(PRODUCT_TSV, "'simple'", q)]
    if model and len(model) >= _MIN_MODEL_LENGTH and any(c.isdigit() for c in model):
        product.append(RecallProduct.model_norm.contains(model))
    if upc := normalize_upc(q):
        product.append(RecallProduct.upc == upc)

    # correlate(None): these are standalone subqueries, not references to the outer Recall.
    ids = union_all(
        select(Recall.id).where(Recall.source_id == q.upper()).correlate(None),
        select(Recall.id).where(_matches(RECALL_TSV, "'english'", q)).correlate(None),
        select(RecallVehicle.recall_id).where(
            or_(
                _matches(VEHICLE_TSV, "'simple'", q),
                _matches(VEHICLE_TSV, "'simple'", unhyphenated),
            )
        ),
        select(RecallProduct.recall_id).where(or_(*product)),
    )
    return query.where(Recall.id.in_(ids))
