"""Recalls that apply to the signed-in user's items. Every query is limited to their own items."""

import uuid

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from recall_radar.api.deps import CurrentUser, DbSession
from recall_radar.api.errors import ApiError
from recall_radar.api.schemas import ItemOut, MatchOut, Page, RecallSummary
from recall_radar.models import Item, Match, MatchStatus, Recall, User

router = APIRouter(prefix="/matches", tags=["matches"])


def _out(match: Match, item: Item, recall: Recall) -> MatchOut:
    return MatchOut(
        id=match.id,
        confidence=match.confidence,
        reasons=match.reasons,
        status=match.status,
        created_at=match.created_at,
        item=ItemOut.model_validate(item),
        recall=RecallSummary.model_validate(recall),
    )


@router.get("", response_model=Page[MatchOut])
def list_matches(
    user: CurrentUser,
    db: DbSession,
    status: MatchStatus = MatchStatus.active,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Page[MatchOut]:
    """Your matches, most recently found first. ?status=active (default)|dismissed|resolved."""
    mine = (Item.user_id == user.id, Match.status == status)
    count = select(func.count(Match.id)).join(Item, Match.item_id == Item.id).where(*mine)
    total = db.scalar(count)
    rows = db.execute(
        select(Match, Item, Recall)
        .join(Item, Match.item_id == Item.id)
        .join(Recall, Match.recall_id == Recall.id)
        .where(*mine)
        .order_by(Match.created_at.desc(), Match.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[MatchOut](
        items=[_out(m, item, recall) for m, item, recall in rows],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


def _set_status(db: Session, user: User, match_id: uuid.UUID, to: MatchStatus) -> MatchOut:
    row = db.execute(
        select(Match, Item, Recall)
        .join(Item, Match.item_id == Item.id)
        .join(Recall, Match.recall_id == Recall.id)
        .where(Match.id == match_id, Item.user_id == user.id)
    ).one_or_none()
    if row is None:  # same answer for someone else's match, so ids can't be probed
        raise ApiError(404, "match_not_found", "Match not found")
    match, item, recall = row
    if match.status is MatchStatus.resolved:
        raise ApiError(409, "match_resolved", "This match is already resolved")
    match.status = to
    db.commit()
    return _out(match, item, recall)


@router.post("/{match_id}/dismiss", response_model=MatchOut)
def dismiss_match(match_id: uuid.UUID, user: CurrentUser, db: DbSession) -> MatchOut:
    """Hide a match you don't care about. It stays dismissed when the matcher finds it again."""
    return _set_status(db, user, match_id, MatchStatus.dismissed)


@router.post("/{match_id}/undismiss", response_model=MatchOut)
def undismiss_match(match_id: uuid.UUID, user: CurrentUser, db: DbSession) -> MatchOut:
    """Bring a dismissed match back to your active list."""
    return _set_status(db, user, match_id, MatchStatus.active)
