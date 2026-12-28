"""The signed-in user's inventory. Every query is limited to their own items."""

import logging
import uuid

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select

from recall_radar.api.deps import CurrentUser, DbSession
from recall_radar.api.errors import ApiError
from recall_radar.api.schemas import ItemIn, ItemOut, Page
from recall_radar.core.identifiers import normalize_model
from recall_radar.models import Item
from recall_radar.workers.tasks import rematch_inventory

log = logging.getLogger(__name__)

router = APIRouter(prefix="/items", tags=["items"])


@router.get("", response_model=Page[ItemOut])
def list_items(
    user: CurrentUser,
    db: DbSession,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Page[ItemOut]:
    """Your items, most recently added first."""
    query = select(Item).where(Item.user_id == user.id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(Item.created_at.desc(), Item.id).limit(limit).offset(offset)
    ).all()
    return Page[ItemOut](
        items=[ItemOut.model_validate(r) for r in rows], total=total, limit=limit, offset=offset
    )


@router.post("", response_model=ItemOut, status_code=status.HTTP_201_CREATED)
def add_item(body: ItemIn, user: CurrentUser, db: DbSession) -> Item:
    item = Item(user_id=user.id, model_norm=normalize_model(body.model_number), **body.model_dump())
    db.add(item)
    db.commit()
    try:
        # ignore_result: otherwise Celery retries the result store for minutes when Redis is down.
        rematch_inventory.apply_async(args=[str(item.id)], retry=False, ignore_result=True)
    except Exception:  # the item is saved; the next ingest's rematch will still find its matches
        log.warning("could not queue rematch", extra={"item_id": str(item.id)}, exc_info=True)
    return item


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(item_id: uuid.UUID, user: CurrentUser, db: DbSession) -> None:
    item = db.scalars(select(Item).where(Item.id == item_id, Item.user_id == user.id)).one_or_none()
    if item is None:  # same answer for someone else's item, so ids can't be probed
        raise ApiError(404, "item_not_found", "Item not found")
    db.delete(item)
    db.commit()
