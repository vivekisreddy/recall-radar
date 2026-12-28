"""Match a user's items to recalls and record the results in the `matches` table.

Signals, strongest first. An item matches a recall if any of them fires; when several do, the
highest confidence wins and every signal is listed in `reasons` so the match can be explained.

    upc            the item's UPC equals a recalled product's UPC                  0.98
    model_number   same normalised model number and the brands agree               0.90
                   same model number but the brand is missing on either side       0.70
    vehicle        same make, model and year as a recalled vehicle                 0.90
                   ... but the recall only covers a sub-type (`applies_to`)        0.60

A VIN is not compared on its own: recalls here list make/model/year, not VIN ranges, and the
item already carries the make/model/year decoded from its VIN.
"""

import logging
import uuid
from dataclasses import dataclass, field

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from recall_radar.core.identifiers import make_spellings, normalize_model
from recall_radar.models import Item, Match, MatchStatus, RecallProduct, RecallVehicle

log = logging.getLogger(__name__)

CONF_UPC = 0.98
CONF_MODEL_BRAND = 0.90
CONF_MODEL_ONLY = 0.70
CONF_VEHICLE = 0.90
CONF_VEHICLE_SUBTYPE = 0.60

# Very short model numbers ("A1", "10") collide across unrelated products.
MIN_MODEL_LEN = 3


@dataclass
class Candidate:
    recall_id: uuid.UUID
    confidence: float
    product_id: uuid.UUID | None = None
    signals: list[str] = field(default_factory=list)
    detail: dict = field(default_factory=dict)

    @property
    def reasons(self) -> dict:
        return {"signals": self.signals, **self.detail}


@dataclass
class MatchResult:
    items: int = 0
    matches: int = 0
    new: int = 0


def _brands_agree(item_brand: str | None, recall_brand: str | None) -> bool | None:
    """True/False when both brands are known ("Acme" agrees with "Acme Brands Inc"), else None."""
    a, b = normalize_model(item_brand), normalize_model(recall_brand)
    if not a or not b:
        return None
    return a in b or b in a


def _upc_variants(upc: str) -> set[str]:
    """The same code padded to each GTIN length, so a UPC-A matches its EAN-13 form, and without
    leading zeros, which notices sometimes drop."""
    digits = upc.lstrip("0")
    if not digits:
        return set()
    return {upc, digits, *(digits.zfill(n) for n in (12, 13, 14))}


def _add(found: dict[uuid.UUID, Candidate], new: Candidate) -> None:
    current = found.get(new.recall_id)
    if current is None:
        found[new.recall_id] = new
        return
    best, other = (new, current) if new.confidence > current.confidence else (current, new)
    signals = list(dict.fromkeys([*current.signals, *new.signals]))
    detail = {**other.detail, **best.detail}  # the strongest signal's facts win a clash
    found[new.recall_id] = Candidate(
        best.recall_id, best.confidence, best.product_id, signals, detail
    )


def find_candidates(db: Session, item: Item) -> dict[uuid.UUID, Candidate]:
    """Every recall the item matches, keyed by recall id."""
    found: dict[uuid.UUID, Candidate] = {}

    if item.upc and (variants := _upc_variants(item.upc)):
        for product in db.scalars(select(RecallProduct).where(RecallProduct.upc.in_(variants))):
            _add(
                found,
                Candidate(
                    product.recall_id,
                    CONF_UPC,
                    product.id,
                    ["upc"],
                    {"upc": product.upc},
                ),
            )

    if item.model_norm and len(item.model_norm) >= MIN_MODEL_LEN:
        products = db.scalars(
            select(RecallProduct).where(RecallProduct.model_norm == item.model_norm)
        )
        for product in products:
            agree = _brands_agree(item.brand, product.brand)
            if agree is False:
                continue
            _add(
                found,
                Candidate(
                    product.recall_id,
                    CONF_MODEL_BRAND if agree else CONF_MODEL_ONLY,
                    product.id,
                    ["model_number"],
                    {"model_number": item.model_norm, "brand_agrees": agree},
                ),
            )

    if item.vehicle_make and item.vehicle_model and item.vehicle_year:
        makes = make_spellings(item.vehicle_make)
        model_key = normalize_model(item.vehicle_model) or ""
        # People also type the make in the model box: "RAM 1500" for a RAM 1500.
        prefixes = {normalize_model(make) or "" for make in makes}
        model_keys = {model_key, *(model_key.removeprefix(p) for p in prefixes)} - {""}
        stored_model = func.regexp_replace(func.upper(RecallVehicle.model), "[^A-Z0-9]", "", "g")
        vehicles = db.scalars(
            select(RecallVehicle).where(
                RecallVehicle.make.in_(makes),
                RecallVehicle.model_year == item.vehicle_year,
                stored_model.in_(model_keys),
            )
        )
        for vehicle in vehicles:
            _add(
                found,
                Candidate(
                    vehicle.recall_id,
                    CONF_VEHICLE_SUBTYPE if vehicle.applies_to else CONF_VEHICLE,
                    None,
                    ["vehicle"],
                    {
                        "vehicle": f"{vehicle.model_year} {vehicle.make} {vehicle.model}",
                        "applies_to": vehicle.applies_to,
                    },
                ),
            )

    return found


def match_item(db: Session, item: Item) -> MatchResult:
    """Bring the item's matches up to date. Safe to run again at any time.

    New matches start as active. A match the user dismissed or resolved keeps its status even
    if it is found again. Active matches that no longer hold (the recall was corrected) are
    removed.
    """
    candidates = find_candidates(db, item)
    existing = set(db.scalars(select(Match.recall_id).where(Match.item_id == item.id)))

    if candidates:
        stmt = insert(Match).values(
            [
                {
                    "item_id": item.id,
                    "recall_id": c.recall_id,
                    "recall_product_id": c.product_id,
                    "confidence": c.confidence,
                    "reasons": c.reasons,
                    "status": MatchStatus.active,
                }
                for c in candidates.values()
            ]
        )
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=["item_id", "recall_id"],
                set_={
                    "recall_product_id": stmt.excluded.recall_product_id,
                    "confidence": stmt.excluded.confidence,
                    "reasons": stmt.excluded.reasons,
                },
            )
        )

    gone = delete(Match).where(Match.item_id == item.id, Match.status == MatchStatus.active)
    if candidates:
        gone = gone.where(Match.recall_id.not_in(list(candidates)))
    db.execute(gone)
    db.commit()
    return MatchResult(items=1, matches=len(candidates), new=len(set(candidates) - existing))


def _match_by_id(db: Session, item_id: uuid.UUID) -> MatchResult:
    """Match one item. If the item is deleted, or a recall's products are replaced, between
    finding its matches and saving them, look again instead of failing the whole run."""
    for _ in range(3):
        item = db.get(Item, item_id)
        if item is None:  # deleted since it was queued
            break
        try:
            return match_item(db, item)
        except IntegrityError:
            db.rollback()  # also expires `item`, so the next pass re-reads it
    else:
        log.warning("item kept changing, skipped", extra={"item_id": str(item_id)})
    return MatchResult()


def rematch(db: Session, item_id: uuid.UUID | None = None) -> MatchResult:
    """Match one item, or every item when `item_id` is None."""
    ids = [item_id] if item_id else list(db.scalars(select(Item.id)))
    total = MatchResult()
    for current in ids:
        result = _match_by_id(db, current)
        total.items += result.items
        total.matches += result.matches
        total.new += result.new
    log.info(
        "rematch finished",
        extra={"items": total.items, "matches": total.matches, "new": total.new},
    )
    return total
