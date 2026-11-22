import uuid

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from recall_radar.api.deps import DbSession
from recall_radar.api.errors import ApiError
from recall_radar.api.schemas import Page, RecallDetail, RecallSummary, SourceCount, Stats
from recall_radar.api.search import search_recalls
from recall_radar.models import Recall, RecallSource

router = APIRouter(prefix="/recalls", tags=["recalls"])


@router.get("", response_model=Page[RecallSummary])
def list_recalls(
    db: DbSession,
    q: str | None = Query(None, max_length=100),
    source: RecallSource | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Page[RecallSummary]:
    """Newest recalls first. Filter by agency with ?source=cpsc|fda|nhtsa, and search with ?q=
    (words, a vehicle, a model number, a UPC or a recall number)."""
    query = select(Recall)
    if source:
        query = query.where(Recall.source == source)
    if q and (q := q.replace("\x00", " ").strip()):  # Postgres text can't hold NUL
        query = search_recalls(query, q)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(Recall.recall_date.desc().nulls_last(), Recall.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[RecallSummary](
        items=[RecallSummary.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/stats", response_model=Stats)
def recall_stats(db: DbSession) -> Stats:
    rows = db.execute(select(Recall.source, func.count()).group_by(Recall.source)).all()
    by_source = [SourceCount(source=s, recalls=n) for s, n in sorted(rows)]
    return Stats(total=sum(c.recalls for c in by_source), by_source=by_source)


@router.get("/{recall_id}", response_model=RecallDetail)
def get_recall(recall_id: uuid.UUID, db: DbSession) -> RecallDetail:
    recall = db.scalars(
        select(Recall)
        .where(Recall.id == recall_id)
        .options(selectinload(Recall.products), selectinload(Recall.vehicles))
    ).one_or_none()
    if recall is None:
        raise ApiError(404, "recall_not_found", "Recall not found")
    return RecallDetail.model_validate(recall)
